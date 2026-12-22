"""Raw measurement harness (WP-SCH-005; TEST-SCH-005-002).

Tiny synthetic instances test the record and the inputs it rejects. Nothing here is a
BENCH-PERF-SCH measurement or an SP-NORMAL/SP-STRESS composition.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import manufacturing_scheduler.replanning as replanning
import pytest
from manufacturing_scheduler import measurement as module
from manufacturing_scheduler.cpsat import SOLVER_VERSION, SolveStatus
from manufacturing_scheduler.cpsat_problem import SchedulingProblem
from manufacturing_scheduler.errors import InvalidProblemError, ReplanError
from manufacturing_scheduler.measurement import Instance, ScaleProfile, measure
from test_cpsat import job, machine, op
from test_replanning import policy


def instance(
    name: str = "i1",
    lots: int = 2,
    machines: int = 1,
    *,
    held: int = 0,
    horizon: int = 100,
) -> Instance:
    """One-step lots; lot ``n`` can use machine ``n % machines`` only."""
    return Instance(
        name,
        SchedulingProblem(
            "tick",
            horizon,
            tuple(machine(f"M{m}") for m in range(machines)),
            tuple(
                job(f"J{n}", (op("o", 10, f"M{n % machines}"),), due=10, held=n < held)
                for n in range(lots)
            ),
        ),
    )


def run(*instances: Instance, **changes: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "policy": policy(),
        "scale": ScaleProfile.SP_NORMAL,
        "repeats": 1,
        "environment": {"host": "unit test, no hardware profile"},
    }
    return measure(instances, **(options | changes))


def untimed(record: dict[str, Any]) -> dict[str, Any]:
    for item in record["runs"]:
        del item["wall_time_ms"]
    return record


def test_the_record_identifies_the_run_and_repeats_apart_from_wall_time() -> None:
    first, second = (run(instance(held=1), repeats=3) for _ in range(2))
    assert first["record_class"] == "RAW_UNACCEPTED"
    assert first["independent_validation"] == "NOT_RUN"
    assert first["scale_profile"] == "SP-NORMAL" and first["seed"] == 7
    assert first["solver_version"] == SOLVER_VERSION
    assert len(first["source"]["commit"]) == 40
    package = Path(module.__file__).parent
    assert first["source"]["package_sha256"] == module._package_digest(package)
    assert first["operator_environment"] == {"host": "unit test, no hardware profile"}
    assert first["input"]["policy"]["solver"]["time_limit_seconds"] == 10.0
    assert first["input"]["instances"][0]["problem"]["jobs"][0]["held"] is True
    assert first["compositions"]["i1"] == {
        "lots": 2,
        "eligible_lots": 1,
        "machines": 1,
        "relevant_tools": 1,
        "operations": 2,
        "unavailability_windows": 0,
    }
    assert all(item["wall_time_ms"] > 0 for item in first["runs"])
    assert json.loads(json.dumps(first)) == first
    assert untimed(first) == untimed(second)
    assert run(instance(held=2))["input_sha256"] != first["input_sha256"]


def test_candidates_and_every_way_of_having_none_are_counted() -> None:
    record = run(
        instance("solved"),
        instance("infeasible", horizon=15),
        instance("held", held=2),
    )
    assert record["counts"] == {
        "runs": 3,
        "outcomes": {"SOLVER_CANDIDATE": 1, "NO_PLAN": 1, "NOTHING_PLANNED": 1},
        "no_plan": 1,
        "fallback": 0,
    }
    solved, infeasible, held = record["runs"]
    assert solved["candidate_feasible"] and solved["solver_status"] == "OPTIMAL"
    assert sorted(p["start_tick"] for p in solved["candidate"]) == [0, 10]
    assert infeasible["candidate"] == held["candidate"] == []
    assert solved["total_tardiness_ticks"] == 10
    assert solved["solver_objective_ticks"] == 100  # the policy weighs tardiness by 10
    assert infeasible["infeasibility_reason"] == "MANDATORY_CONSTRAINT_CONFLICT"
    assert infeasible["total_tardiness_ticks"] is None
    assert not held["candidate_feasible"] and held["solver_status"] is None


def test_fallback_runs_are_counted_with_and_without_a_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = replanning.solve

    def nothing(*args: Any, **options: Any) -> Any:
        return replace(
            real(*args, **options),
            status=SolveStatus.FAILED,
            placements=(),
            objective_ticks=None,
            bound_ticks=None,
            detail="NO_SOLUTION_WITHIN_BUDGET",
        )

    monkeypatch.setattr(replanning, "solve", nothing)
    record = run(instance("fits"), instance("does-not-fit", horizon=15))
    assert record["counts"]["fallback"] == 2 and record["counts"]["no_plan"] == 1
    fits, does_not_fit = record["runs"]
    assert fits["outcome"] == "FALLBACK_CANDIDATE"
    assert fits["action"] == does_not_fit["action"] == "HEURISTIC_FALLBACK"
    assert fits["total_tardiness_ticks"] == 10
    assert fits["solver_objective_ticks"] is None
    assert does_not_fit["fallback_reason"] == "NOT_PLACED_WITHIN_HORIZON"


def test_the_source_digest_follows_every_python_path_and_byte(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.py").write_bytes(b"x = 1\n")
    (tmp_path / "sub" / "b.py").write_bytes(b"y = 1\n")
    seen = [module._package_digest(tmp_path)]
    (tmp_path / "notes.txt").write_bytes(b"not source")
    assert module._package_digest(tmp_path) == seen[0]
    (tmp_path / "a.py").write_bytes(b"x = 2\n")  # same size, other content
    seen.append(module._package_digest(tmp_path))
    (tmp_path / "sub" / "b.py").rename(tmp_path / "sub" / "c.py")
    seen.append(module._package_digest(tmp_path))
    (tmp_path / "new.py").write_bytes(b"")
    seen.append(module._package_digest(tmp_path))
    assert len(set(seen)) == 4


class Reached(Exception):
    pass


def stop_before_solving(monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(*args: Any) -> Any:
        raise Reached

    monkeypatch.setattr(module, "replan", stop)


@pytest.mark.parametrize(
    ("scale", "lots", "machines", "held", "error"),
    [
        (ScaleProfile.SP_NORMAL, 100, 50, 0, Reached),
        (ScaleProfile.SP_NORMAL, 101, 50, 1, Reached),  # a held lot is not eligible
        (ScaleProfile.SP_NORMAL, 101, 50, 0, InvalidProblemError),
        (ScaleProfile.SP_NORMAL, 100, 51, 0, InvalidProblemError),
        (ScaleProfile.SP_STRESS, 250, 100, 0, Reached),
    ],
)
def test_scale_ceilings_are_checked_before_any_solve(
    scale: ScaleProfile,
    lots: int,
    machines: int,
    held: int,
    error: type[Exception],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_before_solving(monkeypatch)
    large = instance("large", lots, machines, held=held)
    with pytest.raises(error):
        run(instance(), large, scale=scale)


@pytest.mark.parametrize(
    "changes",
    [
        {"scale": "SP-NORMAL"},
        {"policy": None},
        {"environment": {}},
        {"environment": {"host": 1}},
        {"repeats": 0},
        {"repeats": 1_001},
        {"repeats": True},
    ],
)
def test_malformed_run_settings_are_rejected(
    changes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    stop_before_solving(monkeypatch)
    with pytest.raises(InvalidProblemError):
        run(instance(), **changes)


def test_malformed_instances_and_an_unknown_source_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_before_solving(monkeypatch)
    with pytest.raises(InvalidProblemError):
        run()
    with pytest.raises(InvalidProblemError, match="unique"):
        run(instance(), instance())
    with pytest.raises(InvalidProblemError):
        Instance("i1", None)  # type: ignore[arg-type]
    with pytest.raises(ReplanError, match="MALFORMED"):
        run(instance(), instance("has space"))

    def no_git(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("git")

    monkeypatch.setattr(module.subprocess, "run", no_git)
    with pytest.raises(InvalidProblemError, match="source revision"):
        run(instance())
