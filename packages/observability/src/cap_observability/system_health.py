"""Platform health aggregator: ``cap.system-health/v1`` (WP-OBS-003; ARCH-OBS-HEALTH).

02 "Health Model": health is per capability and has three states (READY /
DEGRADED / UNAVAILABLE in ``cap.health/v1``); ``SystemHealth`` is an aggregate
signal, not a forced single boolean; missing telemetry is ``NO_DATA``, never a
healthy or zero value (OBS-N7). NFR-OBS-004 / NFR-REL-009: a hard failure of a
mandatory service, or loss of a mandatory dependency, must become visible within
60 s.

Each deployable is observed through one cheap probe:

* ``http``: its ``cap.health/v1`` surface. An unreachable endpoint, a timeout
  or a document that is not ``cap.health/v1`` is ``UNAVAILABLE``; otherwise the
  document's readiness status and its capability checks are taken as reported
  (a 503 from a conforming surface is a valid UNAVAILABLE report).
* ``docker``: the container's own health check, for workers without an HTTP
  surface (outbox relay, Twin consumer). Not running or unhealthy is
  ``UNAVAILABLE``; ``starting`` is ``DEGRADED``.
* ``none``: the deployable has no health surface yet; it is reported as
  ``NO_DATA`` and never counted as healthy.

The system status uses the deployable's platform criticality with the same rule
as a single surface (Item 47 §68), extended for ``NO_DATA``: a REQUIRED
deployable that is UNAVAILABLE makes the system UNAVAILABLE; otherwise any
REQUIRED deployable without data makes it NO_DATA; any other non-READY
REQUIRED or DEGRADABLE deployable makes it DEGRADED.

``Watcher`` keeps the last status per deployable and capability and records each
transition with the time it was first observed, which is what the failure
detection latency measurement reads.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

Status = Literal["READY", "DEGRADED", "UNAVAILABLE", "NO_DATA"]
Criticality = Literal["REQUIRED", "DEGRADABLE", "OPTIONAL"]
ProbeKind = Literal["http", "docker", "none"]
SCHEMA = "cap.system-health/v1"
TARGETS_SCHEMA = "cap.health-targets/v1"
_REPORT_STATUSES = frozenset({"READY", "DEGRADED", "UNAVAILABLE"})


@dataclass(frozen=True)
class Target:
    deployable: str
    criticality: Criticality
    probe: ProbeKind
    url: str | None = None
    container: str | None = None

    def __post_init__(self) -> None:
        if self.criticality not in ("REQUIRED", "DEGRADABLE", "OPTIONAL"):
            raise ValueError(f"{self.deployable}: unknown criticality")
        if self.probe == "http" and not self.url:
            raise ValueError(f"{self.deployable}: http probe needs a url")
        if self.probe == "docker" and not self.container:
            raise ValueError(f"{self.deployable}: docker probe needs a container")
        if self.probe not in ("http", "docker", "none"):
            raise ValueError(f"{self.deployable}: unknown probe kind")


@dataclass(frozen=True)
class Observation:
    deployable: str
    criticality: Criticality
    status: Status
    detail: str
    capabilities: Mapping[str, Status] = field(default_factory=dict)
    duration_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "deployable": self.deployable,
            "criticality": self.criticality,
            "status": self.status,
            "detail": self.detail[:256],
            "capabilities": dict(sorted(self.capabilities.items())),
            "duration_ms": round(self.duration_ms, 3),
        }


Fetch = Callable[[str, float], tuple[int, bytes]]
Inspect = Callable[[str], Mapping[str, Any] | None]


def http_fetch(url: str, timeout: float) -> tuple[int, bytes]:
    """GET ``url``; HTTP error statuses are returned, transport errors raise."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - configured target
            return response.status, response.read(65536)
    except urllib.error.HTTPError as error:
        return error.code, error.read(65536)


def docker_inspect(container: str) -> Mapping[str, Any] | None:
    """``State`` of a container, or None when it does not exist."""
    result = subprocess.run(
        ["docker", "inspect", "--format", "{{json .State}}", container],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        return None
    state: object = json.loads(result.stdout)
    return cast(dict[str, Any], state) if isinstance(state, dict) else None


def _valid_report(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    body = cast(dict[str, Any], raw)
    if body.get("schema") != "cap.health/v1":
        return None
    if body.get("status") not in _REPORT_STATUSES or not isinstance(
        body.get("checks"), list
    ):
        return None
    return body


def observe_http(target: Target, fetch: Fetch, timeout: float) -> Observation:
    assert target.url is not None
    started = time.perf_counter()
    try:
        code, raw = fetch(target.url, timeout)
        body: object = json.loads(raw)
    except (OSError, ValueError) as error:
        return Observation(
            target.deployable,
            target.criticality,
            "UNAVAILABLE",
            f"health surface unreachable: {type(error).__name__}",
            duration_ms=(time.perf_counter() - started) * 1000,
        )
    elapsed = (time.perf_counter() - started) * 1000
    report = _valid_report(body)
    if report is None:
        return Observation(
            target.deployable,
            target.criticality,
            "UNAVAILABLE",
            f"HTTP {code}: not a cap.health/v1 report",
            duration_ms=elapsed,
        )
    checks = [
        cast(dict[str, Any], check)
        for check in cast(list[object], report["checks"])
        if isinstance(check, dict)
    ]
    capabilities: dict[str, Status] = {
        str(check["name"]): check["status"]
        for check in checks
        if check.get("kind") == "capability" and check.get("status") in _REPORT_STATUSES
    }
    status: Status = report["status"] if report.get("live", True) else "UNAVAILABLE"
    return Observation(
        target.deployable,
        target.criticality,
        status,
        f"HTTP {code}: {report['status']}",
        capabilities,
        elapsed,
    )


def observe_docker(target: Target, inspect: Inspect) -> Observation:
    assert target.container is not None
    started = time.perf_counter()
    try:
        state = inspect(target.container)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return Observation(
            target.deployable,
            target.criticality,
            "NO_DATA",
            f"container state unreadable: {type(error).__name__}",
        )
    elapsed = (time.perf_counter() - started) * 1000
    if state is None:
        return Observation(
            target.deployable,
            target.criticality,
            "UNAVAILABLE",
            "container missing",
            duration_ms=elapsed,
        )
    if not state.get("Running"):
        return Observation(
            target.deployable,
            target.criticality,
            "UNAVAILABLE",
            f"container {state.get('Status', 'not running')}",
            duration_ms=elapsed,
        )
    health: object = state.get("Health")
    verdict: object = (
        cast(dict[str, Any], health).get("Status") if isinstance(health, dict) else None
    )
    status: Status = {
        "healthy": "READY",
        "starting": "DEGRADED",
        "unhealthy": "UNAVAILABLE",
    }.get(str(verdict), "NO_DATA")  # type: ignore[assignment]
    return Observation(
        target.deployable,
        target.criticality,
        status,
        f"container running, health {verdict or 'not defined'}",
        duration_ms=elapsed,
    )


def observe(
    target: Target,
    *,
    fetch: Fetch = http_fetch,
    inspect: Inspect = docker_inspect,
    timeout: float = 3.0,
) -> Observation:
    if target.probe == "http":
        return observe_http(target, fetch, timeout)
    if target.probe == "docker":
        return observe_docker(target, inspect)
    return Observation(
        target.deployable, target.criticality, "NO_DATA", "no health surface yet"
    )


def system_status(observations: Iterable[Observation]) -> Status:
    """Item 47 §68 over deployables, with NO_DATA never counted as healthy."""
    status: Status = "READY"
    no_data = False
    for item in observations:
        if item.criticality == "OPTIONAL" or item.status == "READY":
            continue
        if item.criticality == "REQUIRED" and item.status == "UNAVAILABLE":
            return "UNAVAILABLE"
        if item.criticality == "REQUIRED" and item.status == "NO_DATA":
            no_data = True
        elif status == "READY":
            status = "DEGRADED"
    return "NO_DATA" if no_data else status


def _instant(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def system_health(
    environment: str, observations: Sequence[Observation], now: datetime
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "environment": environment,
        "checked_at": _instant(now),
        "status": system_status(observations),
        "deployables": [item.as_dict() for item in observations],
    }


def load_targets(
    path: Path, substitutions: Mapping[str, str] | None = None
) -> tuple[str, list[Target]]:
    """``cap.health-targets/v1``; ``${VAR}`` in url/container comes from ``substitutions``."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != TARGETS_SCHEMA:
        raise ValueError(f"{path}: not a {TARGETS_SCHEMA} document")
    values = dict(substitutions or {})

    def resolve(text: str | None, deployable: str) -> str | None:
        if not text:
            return text
        for name, value in values.items():
            text = text.replace("${" + name + "}", value)
        if "${" in text:
            raise ValueError(f"{deployable}: unresolved variable in {text}")
        return text

    targets: list[Target] = []
    for raw in document["targets"]:
        targets.append(
            Target(
                deployable=raw["deployable"],
                criticality=raw["criticality"],
                probe=raw["probe"],
                url=resolve(raw.get("url"), raw["deployable"]),
                container=resolve(raw.get("container"), raw["deployable"]),
            )
        )
    names = [t.deployable for t in targets]
    if len(names) != len(set(names)):
        raise ValueError(f"{path}: duplicate deployable")
    return str(document["environment"]), targets


@dataclass(frozen=True)
class Transition:
    subject: str  # deployable or deployable/capability, or "system"
    previous: Status | None
    current: Status
    observed_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "from": self.previous,
            "to": self.current,
            "observed_at": _instant(self.observed_at),
        }


class Watcher:
    """Last status per subject; returns the transitions of each new snapshot."""

    def __init__(self) -> None:
        self._last: dict[str, Status] = {}

    def update(self, snapshot: Mapping[str, Any], now: datetime) -> list[Transition]:
        current: dict[str, Status] = {"system": snapshot["status"]}
        for item in snapshot["deployables"]:
            current[item["deployable"]] = item["status"]
            for capability, status in item["capabilities"].items():
                current[f"{item['deployable']}/{capability}"] = status
        changes = [
            Transition(subject, self._last.get(subject), status, now)
            for subject, status in sorted(current.items())
            if self._last.get(subject) != status
        ]
        changes.extend(
            Transition(subject, previous, "NO_DATA", now)
            for subject, previous in sorted(self._last.items())
            if subject not in current and previous != "NO_DATA"
        )
        self._last = {**dict.fromkeys(self._last, "NO_DATA"), **current}
        return changes


def snapshot(
    environment: str,
    targets: Sequence[Target],
    *,
    fetch: Fetch = http_fetch,
    inspect: Inspect = docker_inspect,
    timeout: float = 3.0,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    observations = [
        observe(target, fetch=fetch, inspect=inspect, timeout=timeout)
        for target in targets
    ]
    return system_health(environment, observations, clock())


def watch(
    environment: str,
    targets: Sequence[Target],
    *,
    interval: float,
    rounds: int | None,
    emit: Callable[[dict[str, Any]], None],
    sleep: Callable[[float], None] = time.sleep,
    **probes: Any,
) -> None:
    """Snapshot every ``interval`` seconds; emit each transition as a JSON line."""
    watcher = Watcher()
    count = 0
    while rounds is None or count < rounds:
        report = snapshot(environment, targets, **probes)
        now = datetime.now(UTC)
        for change in watcher.update(report, now):
            emit({"schema": "cap.health-transition/v1", **change.as_dict()})
        count += 1
        if rounds is None or count < rounds:
            sleep(interval)


def main(argv: Sequence[str]) -> int:
    """``system-health TARGETS [--watch SECONDS [--rounds N]]`` with ${VAR} from env."""
    import os

    if not argv:
        print(
            "usage: python -m cap_observability system-health TARGETS [--watch S [--rounds N]]",
            file=sys.stderr,
        )
        return 2
    try:
        environment, targets = load_targets(Path(argv[0]), os.environ)
    except (OSError, ValueError, KeyError) as error:
        print(f"{argv[0]}: {error}", file=sys.stderr)
        return 2
    if "--watch" in argv:
        index = list(argv).index("--watch")
        interval = float(argv[index + 1])
        rounds = (
            int(argv[list(argv).index("--rounds") + 1]) if "--rounds" in argv else None
        )

        def emit(line: dict[str, Any]) -> None:
            print(json.dumps(line), flush=True)

        watch(environment, targets, interval=interval, rounds=rounds, emit=emit)
        return 0
    report = snapshot(environment, targets)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "READY" else 1
