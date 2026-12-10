#!/usr/bin/env python3
"""Failure-detection latency under injected failures (WP-OBS-003; NFR-OBS-004, NFR-REL-009).

For each scenario: wait until the subject deployable is READY in the platform
SystemHealth (``cap_observability.system_health``), inject the failure with a
docker command, poll every ``--interval`` seconds until the subject reports the
expected state, then restore and measure recovery the same way.

The injection command runs in the background while polling continues, and the
detection latency is counted from the instant *before* it is issued: an upper
bound on the time from the failure to its visibility. The docker command's own
duration (slow on a loaded shared host) is reported separately.
Threshold: 60 s (NFR-OBS-004 hard failure; NFR-REL-009 dependency loss).

Usage (targets ${VAR} from the environment, as for ``system-health``)::

    measure_detection.py TARGETS --project cap-platform [--interval 5] [--json OUT]
        [--scenario NAME ...]

Only run it against a disposable/isolated Compose project: it stops containers.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cap_observability.system_health import load_targets, snapshot

THRESHOLD_S = 60.0
TIMEOUT_S = 180.0


@dataclass(frozen=True)
class Scenario:
    name: str
    requirement: str
    subject: str
    inject: tuple[str, ...]  # docker arguments; {p} is the Compose project
    expect: str
    restore: tuple[str, ...]


SCENARIOS = (
    Scenario(
        "core-database-loss",
        "NFR-REL-009",
        "manufacturing-core",
        ("stop", "{p}-postgres-1"),
        "UNAVAILABLE",
        ("start", "{p}-postgres-1"),
    ),
    Scenario(
        "core-process-kill",
        "NFR-OBS-004",
        "manufacturing-core",
        ("kill", "{p}-demo-core-1"),
        "UNAVAILABLE",
        ("start", "{p}-demo-core-1"),
    ),
    Scenario(
        "twin-worker-kill",
        "NFR-OBS-004",
        "digital-twin-service",
        ("kill", "{p}-demo-twin-1"),
        "UNAVAILABLE",
        ("start", "{p}-demo-twin-1"),
    ),
    Scenario(
        "relay-worker-kill",
        "NFR-OBS-004",
        "manufacturing-core-outbox-relay",
        ("kill", "{p}-demo-relay-1"),
        "UNAVAILABLE",
        ("start", "{p}-demo-relay-1"),
    ),
)


def _status(report: dict[str, Any], subject: str) -> str:
    for item in report["deployables"]:
        if item["deployable"] == subject:
            return str(item["status"])
    raise KeyError(subject)


def wait_for(
    probe: Callable[[], dict[str, Any]],
    subject: str,
    expected: str,
    start: float,
    interval: float,
    timeout: float,
) -> tuple[float | None, int, list[str]]:
    """Seconds from ``start`` until ``subject`` reports ``expected`` (None on timeout)."""
    polls = 0
    seen: list[str] = []
    while time.monotonic() - start < timeout:
        status = _status(probe(), subject)
        polls += 1
        if not seen or seen[-1] != status:
            seen.append(status)
        if status == expected:
            return time.monotonic() - start, polls, seen
        time.sleep(interval)
    return None, polls, seen


def docker(arguments: tuple[str, ...], project: str) -> subprocess.Popen[bytes]:
    """Start a docker command without waiting: polling continues while it runs."""
    return subprocess.Popen(
        ["docker", *(a.replace("{p}", project) for a in arguments)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def finish(command: subprocess.Popen[bytes], start: float) -> float:
    if command.wait(timeout=180) != 0:
        raise RuntimeError(f"docker command failed: {command.args}")
    return time.monotonic() - start


def run(
    scenario: Scenario,
    probe: Callable[[], dict[str, Any]],
    project: str,
    interval: float,
) -> dict[str, Any]:
    ready, _, before = wait_for(
        probe, scenario.subject, "READY", time.monotonic(), interval, TIMEOUT_S
    )
    if ready is None:
        return {
            "scenario": scenario.name,
            "result": "NOT_RUN",
            "reason": f"{scenario.subject} never READY: {before}",
        }
    injected_at = datetime.now(UTC)
    start = time.monotonic()
    injection = docker(scenario.inject, project)
    detected, polls, seen = wait_for(
        probe, scenario.subject, scenario.expect, start, interval, TIMEOUT_S
    )
    inject_s = finish(injection, start)  # the failure is complete before restoring
    restore_start = time.monotonic()
    restoring = docker(scenario.restore, project)
    recovered, _, recovery_seen = wait_for(
        probe, scenario.subject, "READY", restore_start, interval, TIMEOUT_S
    )
    restore_s = finish(restoring, restore_start)
    passed = detected is not None and detected <= THRESHOLD_S
    return {
        "scenario": scenario.name,
        "requirement": scenario.requirement,
        "subject": scenario.subject,
        "injection": " ".join(scenario.inject),
        "injected_at": injected_at.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "expected": scenario.expect,
        "inject_command_s": round(inject_s, 3),
        "detection_latency_s": None if detected is None else round(detected, 3),
        "polls_until_detection": polls,
        "statuses_seen": seen,
        "threshold_s": THRESHOLD_S,
        "result": "PASS" if passed else "FAIL",
        "restore_command_s": round(restore_s, 3),
        "recovery_latency_s": None if recovered is None else round(recovered, 3),
        "recovery_statuses_seen": recovery_seen,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("targets", type=Path)
    parser.add_argument("--project", required=True, help="disposable Compose project")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--scenario", action="append", default=[])
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    if (
        args.project == "cap-platform"
        and os.environ.get("CAP_MEASURE_ALLOW_PLATFORM") != "1"
    ):
        parser.error("refusing to stop containers of the shared cap-platform project")
    environment, targets = load_targets(
        args.targets, {**os.environ, "CAP_COMPOSE_PROJECT": args.project}
    )
    chosen = [s for s in SCENARIOS if not args.scenario or s.name in args.scenario]

    def probe() -> dict[str, Any]:
        return snapshot(environment, targets, timeout=3.0)

    results = []
    for scenario in chosen:
        result = run(scenario, probe, args.project, args.interval)
        results.append(result)
        print(json.dumps(result), flush=True)
    summary = {
        "schema": "cap.health-detection-measurement/v1",
        "environment": environment,
        "compose_project": args.project,
        "poll_interval_s": args.interval,
        "probe_timeout_s": 3.0,
        "host": {"machine": platform.machine(), "python": platform.python_version()},
        "results": results,
        "result": "PASS"
        if results and all(r["result"] == "PASS" for r in results)
        else "FAIL",
    }
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0 if summary["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
