#!/usr/bin/env python3
"""WP-PLAT-004: ResourceProfile budget check and cgroup footprint measurement.

NFR-RES-001 (A1): p95 combined cgroup memory <= 12 GiB over a 30-minute
steady window under WP-NORMAL on the accepted 16 GiB host. NFR-RES-002 (A1):
peaks <= 14 GiB without OOM termination. NFR-RES-003 (H0): zero OOM kills in
the 8-hour soak. NFR-RES-008 (C3): mean CPU, p95 CPU and saturation are
characterized (BENCH-RES-FOOTPRINT, RES-SOAK-001).

    footprint.py budget RP-ID
        compose memory limits vs the ResourceProfile (exit 1 on a violation)
    footprint.py measure RP-ID --project NAME --duration S [--interval S]
                         [--warmup S] --out FILE
        sample every running container of the Compose project from cgroup v2
        (memory.current, cpu.stat usage_usec, memory.events oom_kill) and write
        a cap.footprint-measurement/v1 record

A verdict is only given when the run can decide it: the steady bound needs a
window of at least steady_window_seconds with a bound WorkloadProfile and the
HardwareProfile host check; the soak bound needs the soak window. Otherwise the
record says NOT_JUDGED with the reason. Exceeding a bound is a finding, never a
reason to raise a limit. Binding comes from CAP_RELEASE_ID, CAP_ENVIRONMENT_CLASS,
CAP_ENVIRONMENT and CAP_WORKLOAD_PROFILE.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from profiles import compare_host, load_records, observe_host  # noqa: E402

COMPOSE = ROOT / "infra" / "compose" / "compose.yaml"
CGROUP_ROOT = Path("/sys/fs/cgroup")
SCHEMA = "cap.footprint-measurement/v1"
SATURATION = 0.9  # an interval is saturated at >= 90 % of the logical CPUs
UNIT = {"k": 1024, "m": 1024**2, "g": 1024**3}


def limit_bytes(value: str) -> int:
    match = re.fullmatch(r"(\d+)([kmg])", str(value).lower())
    if not match:
        raise ValueError(f"memory limit {value!r} must be like 512m or 1g")
    return int(match[1]) * UNIT[match[2]]


def compose_services(path: Path = COMPOSE) -> dict[str, dict[str, Any]]:
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    return cast(dict[str, dict[str, Any]], document["services"])


def budget(
    profile: Mapping[str, Any], services: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """Limit sums of the profile's services and the rule violations."""
    name = str(profile["compose_profile"])
    members = {n: s for n, s in services.items() if name in (s.get("profiles") or [])}
    problems: list[str] = []
    classes = cast(dict[str, list[str]], profile["service_classes"])
    owner: dict[str, list[str]] = {}
    for cls, names in classes.items():
        for service in names:
            owner.setdefault(service, []).append(cls)
    long_running = one_shot = 0
    for service, spec in sorted(members.items()):
        if len(owner.get(service, [])) != 1:
            problems.append(
                f"{service}: must belong to exactly one service class, has {owner.get(service, [])}"
            )
        try:
            limits = cast(dict[str, Any], spec["deploy"]["resources"]["limits"])
            value = limit_bytes(str(limits["memory"]))
        except (KeyError, TypeError, ValueError) as error:
            problems.append(f"{service}: no usable memory limit ({error})")
            continue
        if spec.get("restart") in (None, "no"):
            one_shot += value
        else:
            long_running += value
    for service in sorted(set(owner) - set(members)):
        problems.append(f"{service}: classified but not in Compose profile {name!r}")
    bounds = cast(dict[str, int], profile["bounds"])
    total = long_running + one_shot
    if total > bounds["peak_memory_bytes"]:
        problems.append(
            f"limit sum {total} B exceeds the peak bound {bounds['peak_memory_bytes']} B (NFR-RES-002)"
        )
    return {
        "resource_profile": profile["id"],
        "compose_profile": name,
        "services": len(members),
        "long_running_limit_bytes": long_running,
        "one_shot_limit_bytes": one_shot,
        "total_limit_bytes": total,
        "peak_bound_bytes": bounds["peak_memory_bytes"],
        "steady_p95_bound_bytes": bounds["steady_p95_memory_bytes"],
        "steady_bound_structural": long_running <= bounds["steady_p95_memory_bytes"],
        "problems": problems,
    }


# ---------------------------------------------------------------- sampling ---


@dataclass(frozen=True)
class Container:
    name: str
    cgroup: Path


@dataclass(frozen=True)
class Reading:
    memory_bytes: int
    cpu_usec: int
    oom_kills: int


def _docker(args: Sequence[str]) -> str:
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True
    ).stdout


def discover(
    project: str,
    docker: Callable[[Sequence[str]], str] = _docker,
    proc: Path = Path("/proc"),
    root: Path = CGROUP_ROOT,
) -> list[Container]:
    ids = docker(
        ["ps", "-q", "--filter", f"label=com.docker.compose.project={project}"]
    ).split()
    containers: list[Container] = []
    for cid in ids:
        info = json.loads(docker(["inspect", cid]))[0]
        name = str(info["Name"]).lstrip("/")
        pid = int(info["State"]["Pid"])
        line = next(
            (
                entry
                for entry in (proc / str(pid) / "cgroup").read_text().splitlines()
                if entry.startswith("0::")
            ),
            None,
        )
        if line is None:
            raise RuntimeError(f"{name}: no cgroup v2 entry")
        containers.append(Container(name, root / line[3:].lstrip("/")))
    return sorted(containers, key=lambda c: c.name)


def read(container: Container) -> Reading:
    memory = int((container.cgroup / "memory.current").read_text())
    cpu = 0
    for line in (container.cgroup / "cpu.stat").read_text().splitlines():
        key, _, value = line.partition(" ")
        if key == "usage_usec":
            cpu = int(value)
    oom = 0
    for line in (container.cgroup / "memory.events").read_text().splitlines():
        key, _, value = line.partition(" ")
        if key == "oom_kill":
            oom = int(value)
    return Reading(memory, cpu, oom)


def nearest_rank(values: Sequence[float], percentile: float) -> float:
    if not values:
        raise ValueError("no samples")
    ordered = sorted(values)
    return ordered[max(1, math.ceil(percentile / 100 * len(ordered))) - 1]


def summarize(
    samples: Sequence[tuple[float, Mapping[str, Reading]]],
    logical_cpus: int,
) -> dict[str, Any]:
    """Combined memory/CPU statistics over (monotonic time, readings) samples.

    A container missing from a later sample (exit, restart, OOM) is reported;
    its memory simply stops counting, which can only lower the sums, so the
    record never claims a clean run when containers vanished.
    """
    if len(samples) < 2:
        raise ValueError("at least two samples are required")
    memory = [
        float(sum(r.memory_bytes for r in readings.values())) for _, readings in samples
    ]
    cpu: list[float] = []
    for (t0, before), (t1, after) in zip(samples, samples[1:], strict=False):
        used = sum(after[n].cpu_usec - before[n].cpu_usec for n in after if n in before)
        cpu.append(used / ((t1 - t0) * 1e6))  # cores in use
    first, last = samples[0][1], samples[-1][1]
    oom = {n: last[n].oom_kills - first[n].oom_kills for n in last if n in first}
    vanished = sorted(set(first) - set(last))
    appeared = sorted(set(last) - set(first))
    return {
        "samples": len(samples),
        "window_seconds": round(samples[-1][0] - samples[0][0], 3),
        "containers": sorted(first),
        "memory_bytes": {
            "p50": nearest_rank(memory, 50),
            "p95": nearest_rank(memory, 95),
            "max": max(memory),
        },
        "cpu_cores": {
            "mean": round(sum(cpu) / len(cpu), 4),
            "p95": round(nearest_rank(cpu, 95), 4),
            "max": round(max(cpu), 4),
            "logical_cpus": logical_cpus,
            "saturated_fraction": round(
                sum(c >= SATURATION * logical_cpus for c in cpu) / len(cpu), 4
            ),
        },
        "oom_kills": {n: k for n, k in sorted(oom.items()) if k},
        "oom_kills_total": sum(oom.values()),
        "vanished_containers": vanished,
        "appeared_containers": appeared,
    }


def verdicts(
    stats: Mapping[str, Any], profile: Mapping[str, Any], binding: Mapping[str, Any]
) -> dict[str, dict[str, str]]:
    bounds = cast(dict[str, int], profile["bounds"])
    window = float(stats["window_seconds"])
    clean = not stats["vanished_containers"] and not stats["appeared_containers"]
    context: list[str] = []
    if not binding.get("workload_profile"):
        context.append("no WorkloadProfile bound")
    if binding.get("host_check") != "MATCH":
        context.append(f"HardwareProfile host check {binding.get('host_check')}")
    if not binding.get("envelope_active"):
        context.append("resource envelope not active")
    if not binding.get("containers_in_envelope"):
        context.append("containers not running in the envelope slice")
    if not binding.get("release_id"):
        context.append("no release bound")

    def judge(ok: bool, need_window: int | None, requirement: str) -> dict[str, str]:
        reasons = list(context)
        if need_window is not None and window < need_window:
            reasons.append(f"window {window:.0f}s < {need_window}s")
        if not clean:
            reasons.append("container set changed during the run")
        if reasons:
            observed = "FAIL" if not ok else "WITHIN_BOUND"
            return {
                "verdict": "NOT_JUDGED",
                "observed": observed,
                "reason": "; ".join(reasons),
                "requirement": requirement,
            }
        return {"verdict": "PASS" if ok else "FAIL", "requirement": requirement}

    p95 = float(stats["memory_bytes"]["p95"])
    peak = float(stats["memory_bytes"]["max"])
    oom = int(stats["oom_kills_total"])
    return {
        "NFR-RES-001": judge(
            p95 <= bounds["steady_p95_memory_bytes"],
            bounds["steady_window_seconds"],
            "p95 combined memory <= steady bound",
        ),
        "NFR-RES-002": judge(
            peak <= bounds["peak_memory_bytes"] and oom == 0,
            None,
            "peak combined memory <= peak bound, no OOM",
        ),
        "NFR-RES-003": judge(
            oom == 0, bounds["soak_window_seconds"], "zero OOM kills over the soak"
        ),
        "NFR-RES-008": {
            "verdict": "CHARACTERIZED",
            "requirement": "mean/p95 CPU and saturation recorded (C3)",
        },
    }


def measure(
    containers: Sequence[Container],
    duration: float,
    interval: float,
    warmup: float,
    reader: Callable[[Container], Reading] = read,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[tuple[float, dict[str, Reading]]]:
    if warmup > 0:
        sleep(warmup)
    samples: list[tuple[float, dict[str, Reading]]] = []
    end = clock() + duration
    while True:
        now = clock()
        readings: dict[str, Reading] = {}
        for container in containers:
            try:
                readings[container.name] = reader(container)
            except FileNotFoundError:
                continue  # the container's cgroup is gone: reported as vanished
        samples.append((now, readings))
        if now >= end:
            return samples
        sleep(min(interval, max(0.0, end - now)))


def _binding(
    environ: Mapping[str, str], profile: Mapping[str, Any], records: Mapping[str, Any]
) -> dict[str, Any]:
    hardware = records[str(profile["hardware_profile"])]
    try:
        mismatches, _ = compare_host(hardware, observe_host())
        host = "MATCH" if not mismatches else "MISMATCH"
    except Exception as error:  # noqa: BLE001 - an unreadable host is UNKNOWN, never MATCH
        host = f"UNKNOWN ({error})"
    from profiles import envelope_problems  # noqa: PLC0415

    return {
        "release_id": environ.get("CAP_RELEASE_ID") or None,
        "environment_class": environ.get("CAP_ENVIRONMENT_CLASS") or None,
        "environment_id": environ.get("CAP_ENVIRONMENT") or None,
        "hardware_profile": hardware["id"],
        "host_check": host,
        "envelope_active": not envelope_problems(hardware),
        "workload_profile": environ.get("CAP_WORKLOAD_PROFILE") or None,
        "resource_profile": profile["id"],
        "measurement_protocol": "MPROT-CAP-01",
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("budget")
    b.add_argument("profile")
    m = sub.add_parser("measure")
    m.add_argument("profile")
    m.add_argument("--project", required=True)
    m.add_argument("--duration", type=float, required=True)
    m.add_argument("--interval", type=float, default=5.0)
    m.add_argument("--warmup", type=float, default=0.0)
    m.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    records = load_records()
    profile = records.get(args.profile)
    if profile is None or profile.get("schema") != "cap.resource-profile/v1":
        print(f"{args.profile}: not a cap.resource-profile/v1 record", file=sys.stderr)
        return 2
    report = budget(profile, compose_services())
    if args.command == "budget":
        print(json.dumps(report, indent=2))
        return 1 if report["problems"] else 0
    try:
        containers = discover(args.project)
    except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
        print(f"footprint: UNAVAILABLE {error}", file=sys.stderr)
        return 2
    if not containers:
        print(
            f"footprint: no running containers in project {args.project!r}",
            file=sys.stderr,
        )
        return 2
    started = datetime.now(UTC)
    samples = measure(containers, args.duration, args.interval, args.warmup)
    stats = summarize(samples, os.cpu_count() or 1)
    binding = _binding(os.environ, profile, records)
    envelope = cast(
        dict[str, Any], records[str(profile["hardware_profile"])]["resource_envelope"]
    )
    binding["containers_in_envelope"] = all(
        str(envelope["slice"]) in c.cgroup.parts for c in containers
    )
    record = {
        "schema": SCHEMA,
        "benchmark": "BENCH-RES-FOOTPRINT",
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "compose_project": args.project,
        "interval_seconds": args.interval,
        "warmup_seconds": args.warmup,
        "binding": binding,
        "budget": report,
        "results": stats,
        "verdicts": verdicts(stats, profile, binding),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    for nfr, verdict in record["verdicts"].items():
        print(
            f"{nfr}: {verdict['verdict']}"
            + (f" ({verdict['reason']})" if "reason" in verdict else "")
        )
    return 1 if any(v["verdict"] == "FAIL" for v in record["verdicts"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
