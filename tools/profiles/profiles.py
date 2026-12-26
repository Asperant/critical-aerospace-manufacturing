#!/usr/bin/env python3
"""WP-PLAT-005: accepted HardwareProfile and measurement-profile records.

WP-PERF-001 adds the canonical WorkloadProfiles (WP-SMALL/NORMAL/STRESS,
SP-NORMAL/STRESS) and the shared measurement protocol MPROT-CAP-01; a
BenchmarkDefinition must name a canonical WorkloadProfile record.
``measurement_context.py`` checks every quantitative NFR's context.

Every quantitative result is bound to its HardwareProfile, resource envelope and
workload (01 Item 82; Item 51 §134-139). The records live in ``records/`` and are
validated against ``schemas/``.

    profiles.py check                  validate every record and their references
    profiles.py host HP-ID             compare this host with the record (exit 1 on a
                                       hardware mismatch; OS/kernel/runtime drift reported)
    profiles.py envelope HP-ID         the envelope slice exists with memory.max equal to
                                       the record's memory_max_bytes (exit 1 otherwise)
    profiles.py override HP-ID SVC...  a Compose override putting the services in the slice
    profiles.py preflight HP-ID [PATH...]
                                       benchmark preflight: host MATCH, envelope active and
                                       persistent-filesystem headroom (WP-OBJ-002,
                                       NFR-RES-004) for the Docker data root and PATHs;
                                       exit 1 if any fails, 2 if headroom is unreadable

One-time host setup of the envelope (root; the user runs it):

    printf '[Slice]\\nMemoryMax=%s\\n' <memory_max_bytes> |
      sudo tee /etc/systemd/system/<slice> && sudo systemctl daemon-reload &&
      sudo systemctl start <slice>
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import jsonschema

HERE = Path(__file__).resolve().parent
RECORDS = HERE / "records"
SCHEMAS = {
    "cap.hardware-profile/v1": HERE / "schemas/hardware-profile.v1.schema.json",
    "cap.measurement-profile/v1": HERE / "schemas/measurement-profile.v1.schema.json",
    "cap.benchmark-definition/v1": HERE / "schemas/benchmark-definition.v1.schema.json",
    "cap.workload-profile/v1": HERE / "schemas/workload-profile.v1.schema.json",
    "cap.measurement-protocol/v1": HERE / "schemas/measurement-protocol.v1.schema.json",
    "cap.resource-profile/v1": HERE / "schemas/resource-profile.v1.schema.json",
}
HARDWARE_FIELDS = (
    "cpu_model",
    "logical_cpus",
    "threads_per_core",
    "memory_bytes",
    "gpu",
)
DRIFT_FIELDS = ("os", "kernel", "container_runtime", "cgroup")
MEMORY_TOLERANCE = 0.01  # firmware/kernel reservations move MemTotal slightly


def load_records(directory: Path = RECORDS) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        records[path.stem] = cast(
            dict[str, Any], json.loads(path.read_text(encoding="utf-8"))
        )
    return records


def check(records: Mapping[str, Mapping[str, Any]]) -> list[str]:
    problems: list[str] = []
    for name, record in records.items():
        schema_path = SCHEMAS.get(str(record.get("schema")))
        if schema_path is None:
            problems.append(f"{name}: unknown schema {record.get('schema')!r}")
            continue
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(
            schema, format_checker=jsonschema.FormatChecker()
        )
        for error in sorted(validator.iter_errors(record), key=lambda e: list(e.path)):
            where = "/".join(str(p) for p in error.path) or "<root>"
            problems.append(f"{name}: {where}: {error.message}")
        if record.get("id") != name:
            problems.append(
                f"{name}: id {record.get('id')!r} differs from the file name"
            )
    for name, record in records.items():
        if record.get("schema") != "cap.measurement-profile/v1":
            continue
        hardware = records.get(str(record.get("hardware_profile")))
        if hardware is None or hardware.get("schema") != "cap.hardware-profile/v1":
            problems.append(
                f"{name}: hardware profile {record.get('hardware_profile')!r} is not a record"
            )
        elif (
            record.get("status") == "ACCEPTED" and hardware.get("status") != "ACCEPTED"
        ):
            problems.append(
                f"{name}: accepted profile binds non-accepted {hardware.get('id')}"
            )
    for name, record in records.items():
        if record.get("schema") != "cap.resource-profile/v1":
            continue
        hardware = records.get(str(record.get("hardware_profile")))
        if hardware is None or hardware.get("schema") != "cap.hardware-profile/v1":
            problems.append(
                f"{name}: hardware profile {record.get('hardware_profile')!r} is not a record"
            )
        bounds = cast(dict[str, int], record.get("bounds") or {})
        if bounds.get("steady_p95_memory_bytes", 0) > bounds.get(
            "peak_memory_bytes", 0
        ):
            problems.append(f"{name}: steady bound exceeds the peak bound")
        envelope = cast(dict[str, Any], (hardware or {}).get("resource_envelope") or {})
        if bounds.get("peak_memory_bytes", 0) > envelope.get("memory_max_bytes", 0):
            problems.append(f"{name}: peak bound exceeds the hardware envelope")
    for name, record in records.items():
        if record.get("schema") != "cap.benchmark-definition/v1":
            continue
        measurement = records.get(str(record.get("measurement_profile")))
        if (
            measurement is None
            or measurement.get("schema") != "cap.measurement-profile/v1"
        ):
            problems.append(
                f"{name}: measurement profile {record.get('measurement_profile')!r} is not a record"
            )
            continue
        if measurement.get("benchmark") != record.get("id"):
            problems.append(
                f"{name}: measurement profile binds benchmark {measurement.get('benchmark')!r}"
            )
        hardware = records.get(str(record.get("hardware_profile")))
        if hardware is None or hardware.get("schema") != "cap.hardware-profile/v1":
            problems.append(
                f"{name}: hardware profile {record.get('hardware_profile')!r} is not a record"
            )
        elif record.get("status") == "ACTIVE" and hardware.get("status") != "ACCEPTED":
            problems.append(
                f"{name}: active benchmark requires an accepted hardware profile"
            )
        workload = records.get(str(record.get("workload_profile")))
        if workload is None or workload.get("schema") != "cap.workload-profile/v1":
            problems.append(
                f"{name}: workload profile {record.get('workload_profile')!r} is not a record"
            )
        elif record.get("status") == "ACTIVE" and workload.get("status") != "CANONICAL":
            problems.append(f"{name}: active benchmark requires a canonical workload")
        if record.get("status") == "ACTIVE" and measurement.get("status") != "ACCEPTED":
            problems.append(
                f"{name}: active benchmark requires an accepted measurement profile"
            )
    return problems


def _run(command: Sequence[str]) -> str:
    try:
        return subprocess.run(
            list(command), capture_output=True, text=True, check=False, timeout=30
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def observe_host(run: Callable[[Sequence[str]], str] = _run) -> dict[str, Any]:
    lscpu = run(["lscpu"])
    model = re.search(r"^Model name:\s*(.+)$", lscpu, re.M)
    threads = re.search(r"^Thread\(s\) per core:\s*(\d+)$", lscpu, re.M)
    meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
    release = dict(
        line.split("=", 1)
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    gpu = (
        run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
        or None
    )
    docker = run(["docker", "version", "--format", "{{.Server.Version}}"])
    driver = run(["docker", "info", "--format", "{{.CgroupDriver}}"])
    return {
        "cpu_model": model.group(1).strip() if model else None,
        "logical_cpus": os.cpu_count(),
        "threads_per_core": int(threads.group(1)) if threads else None,
        "memory_bytes": int(meminfo.split("MemTotal:")[1].split()[0]) * 1024,
        "gpu": gpu.splitlines()[0] if gpu else None,
        "os": release.get("PRETTY_NAME", "").strip('"'),
        "kernel": platform.release(),
        "container_runtime": f"Docker Engine {docker} ({driver} cgroup driver)"
        if docker
        else "",
        "cgroup": run(["stat", "-fc", "%T", "/sys/fs/cgroup"]),
    }


def compare_host(
    record: Mapping[str, Any], observed: Mapping[str, Any]
) -> tuple[list[str], list[str]]:
    """(mismatches, drift): hardware identity must match; software drift is reported."""
    expected = cast(Mapping[str, Any], record["host"])
    mismatches: list[str] = []
    for field in HARDWARE_FIELDS:
        want, have = expected[field], observed.get(field)
        if field == "memory_bytes":
            if not isinstance(have, int) or abs(
                have - int(want)
            ) > MEMORY_TOLERANCE * int(want):
                mismatches.append(f"memory_bytes {have} differs from {want}")
        elif have != want:
            mismatches.append(f"{field} {have!r} differs from {want!r}")
    runtime = str(expected["container_runtime"])
    drift = [
        f"{field} {observed.get(field)!r} (record {expected[field]!r})"
        for field in DRIFT_FIELDS
        if (
            observed.get(field) != expected[field]
            if field != "container_runtime"
            else observed.get(field, "").split(" (")[0] != runtime.split(" (")[0]
        )
    ]
    return mismatches, drift


def slice_cgroup(name: str) -> Path:
    """Where systemd puts a slice: every dash opens a parent slice.

    ``cap-eval-16g.slice`` lives at ``cap.slice/cap-eval.slice/cap-eval-16g.slice``.
    """
    stem = name.removesuffix(".slice")
    parts = stem.split("-")
    return Path(*("-".join(parts[: i + 1]) + ".slice" for i in range(len(parts))))


def envelope_problems(
    record: Mapping[str, Any], cgroup_root: Path = Path("/sys/fs/cgroup")
) -> list[str]:
    envelope = cast(Mapping[str, Any], record["resource_envelope"])
    path = cgroup_root / slice_cgroup(str(envelope["slice"])) / "memory.max"
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return [
            f"{envelope['slice']} is not active ({path} unreadable): run the one-time host setup"
        ]
    if value != str(envelope["memory_max_bytes"]):
        return [
            f"{envelope['slice']} memory.max is {value}, the profile requires {envelope['memory_max_bytes']}"
        ]
    return []


def override(record: Mapping[str, Any], services: Sequence[str]) -> str:
    if not services:
        raise ValueError("at least one service is required")
    slice_name = str(cast(Mapping[str, Any], record["resource_envelope"])["slice"])
    body = {"services": {name: {"cgroup_parent": slice_name} for name in services}}
    return (
        json.dumps(body, indent=2) + "\n"
    )  # JSON is valid YAML for `docker compose -f`


def _hardware(
    records: Mapping[str, Mapping[str, Any]], profile_id: str
) -> Mapping[str, Any]:
    record = records.get(profile_id)
    if record is None or record.get("schema") != "cap.hardware-profile/v1":
        raise SystemExit(f"{profile_id} is not a HardwareProfile record")
    return record


def preflight(
    record: Mapping[str, Any],
    paths: Sequence[Path],
    *,
    observed: Mapping[str, Any] | None = None,
    envelope: Callable[[Mapping[str, Any]], list[str]] = envelope_problems,
    storage: Callable[[Sequence[Path]], tuple[dict[str, float], list[str]]]
    | None = None,
) -> tuple[list[str], list[str]]:
    """(problems, report lines) of the benchmark preflight."""
    mismatches, drift = compare_host(
        record, observed if observed is not None else observe_host()
    )
    problems = [f"host: {line}" for line in mismatches] + [
        f"envelope: {line}" for line in envelope(record)
    ]
    ratios, low = (storage or _storage_headroom)(paths)
    problems += [f"storage: {line}" for line in low]
    lines = [f"DRIFT {line}" for line in drift] + [
        f"storage {point}: {ratio:.1%} free" for point, ratio in sorted(ratios.items())
    ]
    return problems, lines


def _storage_headroom(paths: Sequence[Path]) -> tuple[dict[str, float], list[str]]:
    sys.path.insert(0, str(HERE.parent / "retention"))
    import retention

    policy = retention.load_policy(retention.ROOT)
    mounts = Path("/proc/self/mounts").read_text(encoding="utf-8")
    minimum = float(policy["headroom"]["min_free_ratio"])
    return retention.headroom([retention.docker_root(), *paths], minimum, mounts)


def main(argv: Sequence[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    records = load_records()
    command, args = argv[0], list(argv[1:])
    if command == "check":
        problems = check(records)
        for problem in problems:
            print(problem)
        print(f"profiles: {len(records)} record(s), {len(problems)} problem(s)")
        return 1 if problems else 0
    if command in {"host", "envelope", "override", "preflight"} and args:
        record = _hardware(records, args[0])
        if command == "preflight":
            try:
                problems, lines = preflight(record, [Path(a) for a in args[1:]])
            except (
                Exception
            ) as error:  # retention.Unavailable or an unreadable mount table
                print(f"UNAVAILABLE storage headroom: {error}")
                return 2
            for line in lines + [f"FAIL {problem}" for problem in problems]:
                print(line)
            print(f"{args[0]} preflight: {'PASS' if not problems else 'FAIL'}")
            return 1 if problems else 0
        if command == "host":
            mismatches, drift = compare_host(record, observe_host())
            for line in mismatches:
                print(f"MISMATCH {line}")
            for line in drift:
                print(f"DRIFT {line}")
            print(f"{args[0]}: {'MATCH' if not mismatches else 'NOT THIS HOST'}")
            return 1 if mismatches else 0
        if command == "envelope":
            problems = envelope_problems(record)
            print("\n".join(problems) or f"{args[0]}: envelope active")
            return 1 if problems else 0
        sys.stdout.write(override(record, args[1:]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
