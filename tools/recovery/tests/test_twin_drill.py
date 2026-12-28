"""TEST-DR-003-002: the Twin rebuild drill judges a rebuild only by what it reproduced."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import twin_drill as td  # noqa: E402

T0 = dt.datetime(2026, 12, 25, 2, 0, tzinfo=dt.UTC)


class FakeRuntime:
    def __init__(
        self,
        *,
        snapshots: list[str] | None = None,
        fingerprints: tuple[str, str] = ("12|abc", "12|abc"),
        full: dict[str, Any] | None = None,
        partial: dict[str, Any] | None = None,
        rebuild_exit: int = 0,
    ) -> None:
        self.snapshots = (
            snapshots
            if snapshots is not None
            else ["DEMO-WORLD|PRIMARY|demo-primary-1"]
        )
        self.fingerprints = list(fingerprints)
        self.full = full or {
            "mode": "FULL",
            "events_seen": 40,
            "events_applied": 40,
            "final_event_id": "e40",
            "elapsed_seconds": 1.5,
        }
        self.partial = partial or {
            "mode": "PARTIAL",
            "events_seen": 0,
            "events_applied": 0,
            "final_event_id": "e40",
            "elapsed_seconds": 0.25,
        }
        self.rebuild_exit = rebuild_exit
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: Sequence[str], stdin: str | None
    ) -> subprocess.CompletedProcess[str]:
        argv = list(argv)
        self.calls.append(argv)
        if "twin-rebuild" in argv:
            report = (
                self.full if argv[argv.index("--mode") + 1] == "full" else self.partial
            )
            return subprocess.CompletedProcess(
                argv, self.rebuild_exit, "log line\n" + json.dumps(report) + "\n", ""
            )
        assert stdin is not None
        if "facility_snapshot" in stdin:
            return subprocess.CompletedProcess(argv, 0, "\n".join(self.snapshots), "")
        return subprocess.CompletedProcess(argv, 0, self.fingerprints.pop(0), "")


def run(runtime: FakeRuntime, **kwargs: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "scope": None,
        "benchmark_dataset": None,
        "environment_id": "integration",
        "release_id": "REL-x-1",
    }
    options.update(kwargs)
    return td.drill(runtime, clock=lambda: T0, **options)


def test_an_exact_rebuild_passes_without_claiming_the_benchmark_target() -> None:
    runtime = FakeRuntime()
    record = run(runtime)
    assert record["validation_result"] == "PASS"
    assert record["scope"] == {
        "world_id": "DEMO-WORLD",
        "simulation_run_id": "demo-primary-1",
        "branch_id": "PRIMARY",
    }
    assert record["rebuild_elapsed_s"] == 1.75
    assert record["scale"]["measurement_status"] == "NOT_BENCHMARK_SCALE"
    assert not any("NFR-REC-008" in c["check"] for c in record["checks"])
    modes = [c[c.index("--mode") + 1] for c in runtime.calls if "twin-rebuild" in c]
    assert modes == ["full", "partial"]


def test_a_rebuild_that_changes_the_projection_fails() -> None:
    assert (
        run(FakeRuntime(fingerprints=("12|abc", "12|def")))["validation_result"]
        == "FAIL"
    )


def test_a_full_replay_that_skips_events_fails() -> None:
    full = {
        "mode": "FULL",
        "events_seen": 40,
        "events_applied": 39,
        "final_event_id": "e40",
        "elapsed_seconds": 1.0,
    }
    assert run(FakeRuntime(full=full))["validation_result"] == "FAIL"


def test_a_partial_catch_up_that_still_finds_events_fails() -> None:
    partial = {
        "mode": "PARTIAL",
        "events_seen": 2,
        "events_applied": 2,
        "final_event_id": "e42",
        "elapsed_seconds": 0.1,
    }
    assert run(FakeRuntime(partial=partial))["validation_result"] == "FAIL"


@pytest.mark.parametrize(("elapsed", "expected"), [(3599.0, "PASS"), (3601.0, "FAIL")])
def test_the_60_minute_target_is_judged_only_at_benchmark_scale(
    elapsed: float, expected: str
) -> None:
    full = {
        "mode": "FULL",
        "events_seen": 10,
        "events_applied": 10,
        "final_event_id": "e",
        "elapsed_seconds": elapsed,
    }
    record = run(FakeRuntime(full=full), benchmark_dataset="CHG-080-REFPLANT-v1")
    assert record["scale"]["measurement_status"] == "MEASURED"
    assert record["validation_result"] == expected


@pytest.mark.parametrize(
    "snapshots", [[], ["a|b|c", "d|e|f"]], ids=["none", "ambiguous"]
)
def test_an_unknown_scope_is_unreadable(snapshots: list[str]) -> None:
    with pytest.raises(td.Unreadable):
        run(FakeRuntime(snapshots=snapshots))


def test_an_explicit_scope_skips_discovery() -> None:
    runtime = FakeRuntime(snapshots=[])
    record = run(runtime, scope=("W", "R", "B"))
    assert record["scope"] == {
        "world_id": "W",
        "simulation_run_id": "R",
        "branch_id": "B",
    }


def test_a_failed_rebuild_command_is_unreadable_not_a_pass() -> None:
    with pytest.raises(td.Unreadable):
        run(FakeRuntime(rebuild_exit=1))


def test_scope_values_are_quoted_in_sql() -> None:
    assert td._sql_literal("x'; DROP TABLE t; --") == "'x''; DROP TABLE t; --'"


def test_partial_scope_arguments_are_refused() -> None:
    with pytest.raises(SystemExit):
        td.main(["--world-id", "W", "--release-id", "REL-1"])
