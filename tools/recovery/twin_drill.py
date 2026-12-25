#!/usr/bin/env python3
"""Twin rebuild drill (WP-DR-003: AV-SCEN-08, RES-TWINREBUILD-001, NFR-REC-008).

Digital Twin projections are RC-C: they are rebuilt from Core's retained event
history, never restored as truth (DR-INV-08). The drill:

1. reads the projection scope (world, branch, simulation run) from the Twin
   facility snapshot, or takes it from the arguments;
2. fingerprints every projection entity of that scope;
3. runs ``twin-rebuild --mode full`` then ``--mode partial`` inside the running
   Twin runtime (the supported path: Core history over HTTP, the projection
   advisory lock held, the projection STALE until the no-gap check passes);
4. fingerprints the projection again: a correct rebuild reproduces it exactly;
5. writes a ``cap.rebuild-drill/v1`` record with the measured durations.

NFR-REC-008 (<= 60 min) is only judged for a run declared benchmark-scale with
``--benchmark-dataset``; any other run reports ``NOT_BENCHMARK_SCALE`` and never
claims the target. Exit 0 on PASS, 1 on FAIL, 2 when the runtime cannot be read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

SCHEMA = "cap.rebuild-drill/v1"
TARGET_S = 3600.0
PG_CONTAINER = "cap-platform-postgres-1"
TWIN_CONTAINER = "cap-platform-demo-twin-1"
REPORT_KEYS = {
    "mode",
    "events_seen",
    "events_applied",
    "final_event_id",
    "elapsed_seconds",
}

Runner = Callable[[Sequence[str], str | None], subprocess.CompletedProcess[str]]


class Unreadable(Exception):
    pass


def _run(argv: Sequence[str], stdin: str | None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        input=stdin,
        capture_output=True,
        text=True,
        timeout=7200,
        check=False,
    )


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def psql(run: Runner, sql: str) -> str:
    done = run(
        [
            "docker",
            "exec",
            "-i",
            PG_CONTAINER,
            "sh",
            "-c",
            'exec psql -X -q -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d cap',
        ],
        sql,
    )
    if done.returncode:
        raise Unreadable(f"psql failed (exit {done.returncode})")
    return done.stdout.strip()


def discover_scope(run: Runner) -> tuple[str, str, str]:
    rows = [
        r
        for r in psql(
            run,
            "SELECT world_id || '|' || branch_id || '|' || simulation_run_id "
            "FROM twin.facility_snapshot ORDER BY updated_at DESC;",
        ).splitlines()
        if r
    ]
    if len(rows) != 1:
        raise Unreadable(
            f"{len(rows)} Twin facility snapshots: pass --world-id/--run-id/--branch-id"
        )
    world, branch, run_id = rows[0].split("|")
    return world, run_id, branch


def fingerprint(run: Runner, world: str, branch: str) -> tuple[int, str]:
    out = psql(
        run,
        "SELECT count(*) || '|' || md5(coalesce(string_agg(aggregate_type || chr(31) || "
        "aggregate_id || chr(31) || aggregate_version::text || chr(31) || state::text, "
        "chr(30) ORDER BY aggregate_type, aggregate_id), '')) FROM twin.projection_entity "
        f"WHERE world_id = {_sql_literal(world)} AND branch_id = {_sql_literal(branch)};",
    )
    count, digest = out.split("|")
    return int(count), digest


def rebuild(
    run: Runner, mode: str, world: str, run_id: str, branch: str
) -> dict[str, Any]:
    done = run(
        [
            "docker",
            "exec",
            TWIN_CONTAINER,
            "twin-rebuild",
            "--mode",
            mode,
            "--world-id",
            world,
            "--simulation-run-id",
            run_id,
            "--branch-id",
            branch,
        ],
        None,
    )
    if done.returncode:
        raise Unreadable(f"twin-rebuild --mode {mode} failed (exit {done.returncode})")
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    try:
        report = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise Unreadable(f"twin-rebuild --mode {mode} printed no JSON report") from exc
    if not isinstance(report, dict) or not set(report) >= REPORT_KEYS:
        raise Unreadable(
            f"twin-rebuild --mode {mode} report lacks {sorted(REPORT_KEYS)}"
        )
    return report


def drill(
    run: Runner,
    *,
    scope: tuple[str, str, str] | None,
    benchmark_dataset: str | None,
    environment_id: str,
    release_id: str,
    clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC).replace(
        microsecond=0
    ),
) -> dict[str, Any]:
    world, run_id, branch = scope or discover_scope(run)
    started = clock()
    before = fingerprint(run, world, branch)
    full = rebuild(run, "full", world, run_id, branch)
    partial = rebuild(run, "partial", world, run_id, branch)
    after = fingerprint(run, world, branch)
    ended = clock()
    elapsed = round(
        float(full["elapsed_seconds"]) + float(partial["elapsed_seconds"]), 3
    )
    checks = [
        {
            "check": "full replay applied the retained history",
            "events_seen": full["events_seen"],
            "events_applied": full["events_applied"],
            "result": "PASS"
            if full["events_applied"] == full["events_seen"]
            else "FAIL",
        },
        {
            "check": "partial catch-up after the full replay finds nothing left",
            "events_applied": partial["events_applied"],
            "result": "PASS" if partial["events_applied"] == 0 else "FAIL",
        },
        {
            "check": "rebuilt projection equals the projection before the drill",
            "entities_before": before[0],
            "entities_after": after[0],
            "result": "PASS" if before == after else "FAIL",
        },
    ]
    if benchmark_dataset:
        checks.append(
            {
                "check": "NFR-REC-008 rebuild within 60 minutes at benchmark scale",
                "elapsed_s": elapsed,
                "result": "PASS" if elapsed <= TARGET_S else "FAIL",
            }
        )
    result = "PASS" if all(c["result"] == "PASS" for c in checks) else "FAIL"
    return {
        "schema": SCHEMA,
        "drill_id": f"RBD-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}",
        "drill_type": "RES-TWINREBUILD-001",
        "scenario": "AV-SCEN-08",
        "store": "projection:twin",
        "rebuild_source": "postgres:cap (core.event-history.v1)",
        "scope": {"world_id": world, "simulation_run_id": run_id, "branch_id": branch},
        "environment_id": environment_id,
        "target_release": release_id,
        "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ended_at": ended.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rebuild_elapsed_s": elapsed,
        "reports": {"full": full, "partial": partial},
        "scale": {
            "benchmark_dataset": benchmark_dataset,
            "events": full["events_seen"],
            "measurement_status": "MEASURED"
            if benchmark_dataset
            else "NOT_BENCHMARK_SCALE",
            "target_s": TARGET_S,
        },
        "checks": checks,
        "validation_result": result,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Twin rebuild drill (WP-DR-003)")
    parser.add_argument("--world-id")
    parser.add_argument("--run-id")
    parser.add_argument("--branch-id")
    parser.add_argument(
        "--benchmark-dataset", help="retained benchmark dataset identity"
    )
    parser.add_argument("--environment-id", default="integration")
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    parts = (args.world_id, args.run_id, args.branch_id)
    if any(parts) and not all(parts):
        parser.error("give all of --world-id, --run-id and --branch-id, or none")
    try:
        record = drill(
            _run,
            scope=(args.world_id, args.run_id, args.branch_id) if all(parts) else None,
            benchmark_dataset=args.benchmark_dataset,
            environment_id=args.environment_id,
            release_id=args.release_id,
        )
    except Unreadable as exc:
        print(f"twin drill UNREADABLE: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(record, indent=2, sort_keys=True)
    if args.out:
        args.out.write_text(text + "\n", "utf-8")
    print(text)
    return 0 if record["validation_result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
