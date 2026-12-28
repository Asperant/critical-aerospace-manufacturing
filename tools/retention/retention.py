#!/usr/bin/env python3
"""WP-OBJ-002: storage retention/quota policy of the platform runtime (NFR-RES-006, NFR-OBS-009, NFR-RES-004).

``infra/retention/policy.json`` names every storage family, the limit that bounds
it and where the limit is enforced. This tool checks that policy against reality:

    check                 the repository definitions enforce the policy: every
                          container has bounded logs, OpenObserve expires telemetry
                          after >= 7 days, JetStream/Valkey/SeaweedFS limits match,
                          every named volume and bucket is classified, every CI
                          artifact upload has retention-days (exit 1 otherwise)
    usage [--otlp]        measured bytes per class (Docker volumes, artifact
                          registry) against the class quota; --otlp also exports
                          them as cap.storage.* gauges (exit 1 over quota)
    headroom [PATH...]    free persistent-filesystem capacity >= the policy ratio
                          (20%, NFR-RES-004) for the Docker data root and PATHs;
                          the benchmark preflight calls this (exit 1 below it)
    host                  the shared Docker daemon bounds its build cache as the
                          policy says (exit 1 otherwise, with the admin command)

Exit status: 0 PASS, 1 FAIL, 2 input unavailable (never PASS).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

ROOT = Path(__file__).resolve().parents[2]
# The NATS server configuration (WP-SEC-002 accounts + WP-OBJ-002 JetStream limits).
NATS_CONF = "/etc/nats/cap.conf"
NATS_CONFIG = "nats-server-conf"
POLICY = "infra/retention/policy.json"
COMPOSE_FILES = ("infra/compose/compose.yaml", "infra/observability/compose.yaml")
WORKFLOWS = ".github/workflows"
KINDS = ("EXPIRE", "QUOTA", "RETAINED")
DAEMON_JSON = Path("/etc/docker/daemon.json")


class Unavailable(Exception):
    pass


def load_policy(root: Path) -> dict[str, Any]:
    try:
        policy = json.loads((root / POLICY).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise Unavailable(f"{POLICY}: {error}") from error
    if policy.get("schema") != "cap.retention-policy/v1":
        raise Unavailable(f"{POLICY}: schema must be cap.retention-policy/v1")
    return cast(dict[str, Any], policy)


def classes(policy: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in policy["classes"]}


def load_compose(root: Path, path: str) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any], yaml.safe_load((root / path).read_text(encoding="utf-8"))
        )
    except (OSError, yaml.YAMLError) as error:
        raise Unavailable(f"{path}: {error}") from error


def _command(service: Mapping[str, Any]) -> list[str]:
    command = service.get("command", [])
    return (
        shlex.split(command) if isinstance(command, str) else [str(c) for c in command]
    )


def _flag(command: Sequence[str], name: str) -> str | None:
    for index, part in enumerate(command):
        if part == name and index + 1 < len(command):
            return command[index + 1]
        if part.startswith(name + "="):
            return part.split("=", 1)[1]
    return None


def policy_problems(policy: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    ids = [c.get("id") for c in policy.get("classes", [])]
    if len(ids) != len(set(ids)):
        problems.append("policy: class ids are not unique")
    for c in policy.get("classes", []):
        for key in ("id", "families", "kind", "limit", "enforced_by"):
            if key not in c:
                problems.append(f"policy: class {c.get('id')} lacks {key}")
        if c.get("kind") not in KINDS:
            problems.append(
                f"policy: class {c.get('id')} kind must be one of {', '.join(KINDS)}"
            )
        if c.get("kind") in ("EXPIRE", "QUOTA") and not c.get("limit"):
            problems.append(f"policy: {c.get('kind')} class {c.get('id')} has no limit")
    telemetry = classes(policy).get("telemetry", {}).get("limit", {})
    if not telemetry or int(telemetry.get("days", 0)) < max(
        7, int(telemetry.get("min_days", 7))
    ):
        problems.append("policy: telemetry must be kept at least 7 days (NFR-OBS-009)")
    audit = classes(policy).get("audit-records", {})
    telemetry_store = (classes(policy).get("telemetry", {}).get("store") or {}).get(
        "service"
    )
    if audit.get("kind") != "RETAINED" or (audit.get("store") or {}).get("service") in (
        None,
        telemetry_store,
    ):
        problems.append(
            "policy: audit records must be RETAINED in a store other than telemetry "
            "(NFR-OBS-007)"
        )
    ratio = policy.get("headroom", {}).get("min_free_ratio")
    if not isinstance(ratio, int | float) or ratio < 0.20:
        problems.append(
            "policy: headroom.min_free_ratio must be at least 0.20 (NFR-RES-004)"
        )
    return problems


def definition_problems(root: Path, policy: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    by_id = classes(policy)
    logs = by_id["container-logs"]["limit"]
    volumes_classified = {
        (c["store"].get("compose"), c["store"]["volume"])
        for c in policy["classes"]
        if isinstance(c.get("store"), dict) and "volume" in c["store"]
    }
    services: dict[str, dict[str, Any]] = {}
    for path in COMPOSE_FILES:
        compose = load_compose(root, path)
        for name, service in (compose.get("services") or {}).items():
            services[name] = service
            logging = service.get("logging") or {}
            options = logging.get("options") or {}
            if (
                logging.get("driver") != "json-file"
                or options.get("max-size") != logs["max_size"]
                or str(options.get("max-file")) != str(logs["max_file"])
            ):
                problems.append(
                    f"{path}: service {name} has no bounded json-file logging "
                    f"(max-size {logs['max_size']}, max-file {logs['max_file']})"
                )
        for volume in compose.get("volumes") or {}:
            if (path, volume) not in volumes_classified:
                problems.append(
                    f"{path}: named volume {volume} is not classified in {POLICY}"
                )
    for c in policy["classes"]:
        store = c.get("store") or {}
        if "service" in store and store["service"] not in services:
            problems.append(
                f"{POLICY}: class {c['id']} names unknown service {store['service']}"
            )

    o2 = (services.get("openobserve") or {}).get("environment") or {}
    days = o2.get("ZO_COMPACT_DATA_RETENTION_DAYS")
    if str(days) != str(by_id["telemetry"]["limit"]["days"]):
        problems.append(
            f"openobserve: ZO_COMPACT_DATA_RETENTION_DAYS is {days!r}, the policy requires "
            f"{by_id['telemetry']['limit']['days']}"
        )

    compose = load_compose(root, "infra/compose/compose.yaml")
    nats = services.get("nats") or {}
    if _command(nats)[:2] != ["-c", NATS_CONF]:
        problems.append(
            f"nats: must start from the bounded configuration (-c {NATS_CONF})"
        )
    config = str(
        ((compose.get("configs") or {}).get(NATS_CONFIG) or {}).get("content", "")
    )
    for key in ("max_file_store", "max_memory_store"):
        expected = by_id["broker"]["limit"][key]
        if not re.search(
            rf"^\s*{key}:\s*{re.escape(expected)}\s*$", config, re.MULTILINE
        ):
            problems.append(f"nats: jetstream {key} must be {expected}")
    if re.search(r"max_age", config):
        problems.append(
            "nats: a server-wide max_age would expire published facts (01 Item 72)"
        )

    valkey = _command(services.get("valkey") or {})
    cache = by_id["cache"]["limit"]
    if (
        _flag(valkey, "--maxmemory") != cache["maxmemory"]
        or _flag(valkey, "--maxmemory-policy") != cache["maxmemory_policy"]
    ):
        problems.append(
            f"valkey: --maxmemory {cache['maxmemory']} --maxmemory-policy {cache['maxmemory_policy']} required"
        )
    if _flag(valkey, "--save") != "" or _flag(valkey, "--appendonly") != "no":
        problems.append(
            "valkey: persistence must stay disabled (--save '' --appendonly no)"
        )

    namespace = " ".join(_command(services.get("temporal-namespace") or {}))
    retention_value = by_id["workflow-history"]["limit"]["retention"]
    for verb in ("create", "update"):
        if not re.search(
            rf"namespace {verb} [^;]*--retention {re.escape(retention_value)}",
            namespace,
        ):
            problems.append(
                f"temporal-namespace: namespace {verb} must set --retention {retention_value}"
            )

    weed = _command(services.get("seaweedfs") or {})
    store = by_id["object-store"]["limit"]
    if _flag(weed, "-master.volumeSizeLimitMB") != str(
        store["volume_size_limit_mb"]
    ) or _flag(weed, "-volume.max") != str(store["volume_max"]):
        problems.append(
            f"seaweedfs: -master.volumeSizeLimitMB={store['volume_size_limit_mb']} -volume.max={store['volume_max']} required"
        )

    buckets = {
        c["store"]["bucket"]
        for c in policy["classes"]
        if "bucket" in (c.get("store") or {})
    }
    stack = (root / "infra/compose/stack.sh").read_text(encoding="utf-8")
    declared = set(
        re.findall(r"\bcap-(?:artifacts-rc-[a-z]|mlflow-artifacts)\b", stack)
    )
    for bucket in sorted(declared - buckets):
        problems.append(
            f"infra/compose/stack.sh: bucket {bucket} is not classified in {POLICY}"
        )

    max_days = int(by_id["ci-artifacts"]["limit"]["max_days"])
    for workflow in sorted((root / WORKFLOWS).glob("*.yml")):
        problems.extend(
            upload_problems(
                workflow.relative_to(root).as_posix(),
                workflow.read_text(encoding="utf-8"),
                max_days,
            )
        )
    return problems


def upload_problems(path: str, text: str, max_days: int) -> list[str]:
    problems: list[str] = []
    data = yaml.safe_load(text) or {}
    for job_name, job in (data.get("jobs") or {}).items():
        for index, step in enumerate(job.get("steps") or []):
            if not str(step.get("uses", "")).startswith("actions/upload-artifact@"):
                continue
            days = (step.get("with") or {}).get("retention-days")
            label = f"{path}: job {job_name} step {index + 1} ({step.get('name') or 'upload-artifact'})"
            if days is None:
                problems.append(f"{label} uploads an artifact without retention-days")
            elif not str(days).isdigit() or not 1 <= int(days) <= max_days:
                problems.append(
                    f"{label} retention-days {days!r} is not within 1..{max_days}"
                )
    return problems


# --- measurement -----------------------------------------------------------

UNITS = {
    "B": 1,
    "kB": 10**3,
    "KB": 10**3,
    "MB": 10**6,
    "GB": 10**9,
    "TB": 10**12,
    "KiB": 2**10,
    "MiB": 2**20,
    "GiB": 2**30,
}


def parse_size(text: str) -> int:
    match = re.fullmatch(r"\s*([0-9.]+)\s*([A-Za-z]+)\s*", text)
    if not match or match[2] not in UNITS:
        raise Unavailable(f"unreadable size {text!r}")
    return int(float(match[1]) * UNITS[match[2]])


Run = Callable[[Sequence[str]], str]


def run(command: Sequence[str]) -> str:
    try:
        return subprocess.run(
            list(command), capture_output=True, text=True, check=True, timeout=300
        ).stdout
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise Unavailable(f"{' '.join(command)}: {error}") from error


def volume_sizes(runner: Run = run) -> dict[str, int]:
    rows = json.loads(
        runner(["docker", "system", "df", "-v", "--format", "{{json .Volumes}}"])
        or "[]"
    )
    return {row["Name"]: parse_size(row["Size"]) for row in rows}


def registry_bytes(dsn: str) -> dict[str, int]:
    import psycopg

    try:
        with psycopg.connect(dsn, connect_timeout=10) as conn:
            rows = conn.execute(
                "SELECT retention_class, coalesce(sum(size_bytes), 0) FROM artifact.artifact_version "
                "WHERE lifecycle_status <> 'DELETED' GROUP BY retention_class"
            ).fetchall()
    except psycopg.Error as error:
        # The class name only: a connection error can echo the DSN (credentials).
        raise Unavailable(f"artifact registry: {type(error).__name__}") from error
    return {str(r[0]): int(r[1]) for r in rows}


REGISTRY_CLASS = {
    "artifacts-critical": "RC-B",
    "artifacts-rebuildable": "RC-C",
    "artifacts-ephemeral": "RC-D",
}


@dataclass
class Usage:
    cls: str
    source: str
    used_bytes: int | None
    quota_bytes: int | None

    @property
    def status(self) -> str:
        if self.used_bytes is None:
            return "UNMEASURED"
        if self.quota_bytes is not None and self.used_bytes > self.quota_bytes:
            return "OVER_QUOTA"
        return "WITHIN"


def measure(
    policy: Mapping[str, Any],
    projects: Mapping[str, str],
    volumes: Mapping[str, int],
    registry: Mapping[str, int] | None,
) -> list[Usage]:
    usages: list[Usage] = []
    for c in policy["classes"]:
        store = c.get("store") or {}
        quota = c["limit"].get("quota_bytes")
        if "volume" in store:
            name = f"{projects[store['compose']]}_{store['volume']}"
            usages.append(Usage(c["id"], f"volume {name}", volumes.get(name), quota))
        elif c["id"] in REGISTRY_CLASS:
            used = (
                None if registry is None else registry.get(REGISTRY_CLASS[c["id"]], 0)
            )
            usages.append(
                Usage(
                    c["id"], f"artifact registry {REGISTRY_CLASS[c['id']]}", used, quota
                )
            )
    return usages


def export_gauges(usages: Iterable[Usage], free: Mapping[str, float]) -> None:
    sys.path.insert(0, str(ROOT / "packages/observability/src"))
    from cap_observability.telemetry import configure
    from opentelemetry import metrics
    from opentelemetry.metrics import CallbackOptions, Observation

    telemetry = configure("cap-retention", "0.1.0")
    if not telemetry.endpoint:
        raise Unavailable("OTEL_EXPORTER_OTLP_ENDPOINT is not set")
    meter = metrics.get_meter("cap.retention")
    rows = list(usages)

    def used(_: CallbackOptions) -> list[Observation]:
        return [
            Observation(
                u.used_bytes,
                {"cap.storage.class": u.cls, "cap.storage.source": u.source},
            )
            for u in rows
            if u.used_bytes is not None
        ]

    def quota(_: CallbackOptions) -> list[Observation]:
        return [
            Observation(u.quota_bytes, {"cap.storage.class": u.cls})
            for u in rows
            if u.quota_bytes is not None
        ]

    def ratio(_: CallbackOptions) -> list[Observation]:
        return [
            Observation(value, {"cap.storage.mount": mount})
            for mount, value in free.items()
        ]

    meter.create_observable_gauge("cap.storage.usage", [used], unit="By")
    meter.create_observable_gauge("cap.storage.quota", [quota], unit="By")
    meter.create_observable_gauge("cap.storage.free_ratio", [ratio], unit="1")
    telemetry.shutdown()


# --- headroom ---------------------------------------------------------------


def mount_point(path: Path, mounts_text: str) -> str:
    """The mount point of the filesystem holding path (from /proc/self/mounts)."""
    target = os.path.normpath(str(path))
    best = "/"
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        point = parts[1].replace("\\040", " ")
        if (target == point or target.startswith(point.rstrip("/") + "/")) and len(
            point
        ) > len(best):
            best = point
    return best


def free_ratio(
    point: str, statvfs: Callable[[str], os.statvfs_result] = os.statvfs
) -> float:
    stats = statvfs(point)
    if stats.f_blocks == 0:
        raise Unavailable(f"{point}: filesystem reports no blocks")
    return stats.f_bavail / stats.f_blocks


def headroom(
    paths: Sequence[Path],
    minimum: float,
    mounts_text: str,
    statvfs: Callable[[str], os.statvfs_result] = os.statvfs,
) -> tuple[dict[str, float], list[str]]:
    ratios: dict[str, float] = {}
    for path in paths:
        point = mount_point(path, mounts_text)
        try:
            ratios[point] = free_ratio(point, statvfs)
        except OSError as error:
            raise Unavailable(f"{point}: {error}") from error
    problems = [
        f"{point}: {ratio:.1%} free, below the required {minimum:.0%} (NFR-RES-004)"
        for point, ratio in sorted(ratios.items())
        if ratio < minimum
    ]
    return ratios, problems


def docker_root(runner: Run = run) -> Path:
    return Path(
        runner(["docker", "info", "--format", "{{.DockerRootDir}}"]).strip()
        or "/var/lib/docker"
    )


# --- host -------------------------------------------------------------------


def host_problems(policy: Mapping[str, Any], daemon_text: str | None) -> list[str]:
    expected = classes(policy)["image-build-cache"]["limit"]["default_keep_storage"]
    command = (
        "sudo python3 - <<'PY'  # merge into /etc/docker/daemon.json; effective at the next planned daemon restart\n"
        "import json, pathlib; p = pathlib.Path('/etc/docker/daemon.json')\n"
        "d = json.loads(p.read_text()) if p.exists() else {}\n"
        f"d.setdefault('builder', {{}})['gc'] = {{'enabled': True, 'defaultKeepStorage': '{expected}'}}\n"
        "p.write_text(json.dumps(d, indent=2) + '\\n')\nPY"
    )
    if daemon_text is None:
        return [
            f"{DAEMON_JSON} does not exist: the build cache is unbounded. Host administrator:\n{command}"
        ]
    try:
        gc = json.loads(daemon_text).get("builder", {}).get("gc", {})
    except json.JSONDecodeError as error:
        raise Unavailable(f"{DAEMON_JSON}: {error}") from error
    if gc.get("enabled") is not True or gc.get("defaultKeepStorage") != expected:
        return [
            f"{DAEMON_JSON}: builder.gc must be enabled with defaultKeepStorage {expected}. Host administrator:\n{command}"
        ]
    return []


def _projects(root: Path) -> dict[str, str]:
    return {path: str(load_compose(root, path).get("name")) for path in COMPOSE_FILES}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    usage = sub.add_parser("usage")
    usage.add_argument(
        "--project",
        action="append",
        default=[],
        metavar="COMPOSE=NAME",
        help="override a compose project name",
    )
    usage.add_argument("--otlp", action="store_true")
    room = sub.add_parser("headroom")
    room.add_argument("paths", nargs="*", type=Path)
    sub.add_parser("host")
    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.root)
        problems = policy_problems(policy)
        if args.command == "check":
            problems += definition_problems(args.root, policy)
            for problem in problems:
                print(f"PROBLEM {problem}", file=sys.stderr)
            if not problems:
                print(
                    f"retention policy: {len(policy['classes'])} classes enforced by the definitions"
                )
            return 1 if problems else 0
        if problems:
            for problem in problems:
                print(f"PROBLEM {problem}", file=sys.stderr)
            return 1
        mounts = Path("/proc/self/mounts").read_text(encoding="utf-8")
        minimum = float(policy["headroom"]["min_free_ratio"])
        if args.command == "headroom":
            ratios, problems = headroom([docker_root(), *args.paths], minimum, mounts)
            for point, ratio in sorted(ratios.items()):
                print(f"{point}: {ratio:.1%} free (minimum {minimum:.0%})")
        elif args.command == "host":
            text = (
                DAEMON_JSON.read_text(encoding="utf-8")
                if DAEMON_JSON.exists()
                else None
            )
            problems = host_problems(policy, text)
            if not problems:
                print("host: build cache bounded as the policy requires")
        else:
            projects = _projects(args.root)
            for override in args.project:
                compose, _, name = override.partition("=")
                projects[compose] = name
            dsn = os.environ.get("CAP_ARTIFACT_REGISTRY_DSN")
            usages = measure(
                policy, projects, volume_sizes(), registry_bytes(dsn) if dsn else None
            )
            for u in usages:
                used = "-" if u.used_bytes is None else f"{u.used_bytes}"
                quota = "-" if u.quota_bytes is None else f"{u.quota_bytes}"
                print(
                    f"{u.status:10} {u.cls:22} {u.source:45} used {used} quota {quota}"
                )
            problems = [
                f"{u.cls}: {u.used_bytes} bytes exceed the quota {u.quota_bytes}"
                for u in usages
                if u.status == "OVER_QUOTA"
            ]
            if args.otlp:
                ratios, _ = headroom([docker_root()], minimum, mounts)
                export_gauges(usages, ratios)
                print(
                    "exported cap.storage.usage, cap.storage.quota and cap.storage.free_ratio"
                )
    except Unavailable as error:
        print(f"UNAVAILABLE: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
