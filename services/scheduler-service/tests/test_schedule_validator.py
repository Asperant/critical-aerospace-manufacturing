"""Independent schedule validator (FR-SCH-005, TEST-SCH-VALIDATOR).

Inputs are the published contract fixtures (a Core scheduling snapshot and a scheduler
recovery plan), changed one field at a time. Development fixtures only: nothing here
is AV-SCEN-01/02 acceptance or evidence from a real producer.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import schedule_validator.validator as validator_module
from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import Registry
from schedule_validator import (
    COVERAGE,
    VALIDATOR_ID,
    Constraint,
    Coverage,
    Status,
    unverified,
    validate,
)
from schedule_validator.evidence import encode_evidence

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "services" / "scheduler-service" / "src"
NOW = datetime(2026, 10, 27, 8, 2, tzinfo=UTC)
Json = dict[str, Any]
Change = Callable[[Json, Json], None]


def _load(relative: str) -> Json:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


SNAPSHOT = _load(
    "services/manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
)
FIXTURE_PLAN = _load("services/scheduler-service/contracts/v1/recovery-plan.v1.json")


def inputs() -> tuple[Json, Json]:
    """A plan with only candidate A (feasible in the checkable subset) and its snapshot."""
    plan = copy.deepcopy(FIXTURE_PLAN)
    plan["candidate_schedules"] = [
        c for c in plan["candidate_schedules"] if c["candidate_id"] == "FIXTURE-CAND-A"
    ]
    plan["recommended_candidate_id"] = "FIXTURE-CAND-A"
    return plan, copy.deepcopy(SNAPSHOT)


def assignments(plan: Json) -> list[Json]:
    return plan["candidate_schedules"][0]["assignments"]


def codes(report: Any) -> set[tuple[str, str]]:
    return {(str(v.scope), v.code) for v in report.violations}


def run(change: Change | None = None, now: object = NOW) -> Any:
    plan, snapshot = inputs()
    if change is not None:
        change(plan, snapshot)
    return validate(plan, snapshot, now=now)


# ---- the published fixtures themselves


def test_inputs_are_valid_against_the_published_contracts() -> None:
    registry = Registry.load(ROOT / "packages" / "contracts" / "registry")
    plan, snapshot = inputs()
    for contract, payload in (
        ("scheduler.recovery-plan.v1", plan),
        ("core.scheduling-snapshot.v1", snapshot),
    ):
        BoundaryValidator(registry.get(contract), ROOT).validate(
            payload, role="consumer"
        )


def test_the_clean_candidate_is_incomplete_never_valid_and_says_what_is_unverified() -> (
    None
):
    report = run()
    assert report.status is Status.INCOMPLETE and not report.violations
    assert report.validator_id == VALIDATOR_ID and report.checked_at == NOW
    open_constraints = {
        c.value for c, (cov, _) in COVERAGE.items() if cov is not Coverage.CHECKED
    }
    assert set(report.unverified) == open_constraints | {"PLAN_DIGEST_INTEGRITY"}
    assert (
        report.world_id == "PRIMARY"
        and report.plan_id == FIXTURE_PLAN["recovery_plan_id"]
    )
    assert report.plan_content_digest == FIXTURE_PLAN["content_digest"]
    assert report.recommended_candidate_id == "FIXTURE-CAND-A"


def test_evidence_is_deterministic_exactly_bound_and_fails_closed() -> None:
    report = run()
    evidence = encode_evidence(report)
    assert evidence == encode_evidence(report)
    assert evidence["status"] == "INCOMPLETE"
    binding = evidence["source_binding"]
    assert binding["world_id"] == "PRIMARY"
    assert binding["snapshot_revision"] == SNAPSHOT["snapshot_revision"]
    assert binding["plan_id"] == FIXTURE_PLAN["recovery_plan_id"]
    assert binding["plan_content_digest"] == FIXTURE_PLAN["content_digest"]
    assert binding["candidate_id"] == "FIXTURE-CAND-A"
    assert binding["run_id"] is None
    assert binding["branch_id"] is None
    assert binding["active_schedule_id"] is None
    assert binding["active_schedule_revision"] is None
    assert evidence["plan_digest_integrity"] == "UNVERIFIED"
    assert {"run_id", "branch_id", "active_schedule_id"} <= set(evidence["unverified"])


def test_evidence_contract_rejects_a_valid_claim_with_missing_bindings() -> None:
    registry = Registry.load(ROOT / "packages" / "contracts" / "registry")
    evidence = encode_evidence(run())
    evidence["status"] = "VALID"
    with pytest.raises(ContractViolation):
        BoundaryValidator(
            registry.get("scheduler.schedule-validation-evidence.v1"), ROOT
        ).validate(evidence, role="producer")


def test_the_whole_fixture_plan_fails_because_one_candidate_is_infeasible() -> None:
    report = validate(FIXTURE_PLAN, SNAPSHOT, now=NOW)
    by_id = {c.candidate_id: c for c in report.candidates}
    assert by_id["FIXTURE-CAND-A"].status is Status.INCOMPLETE
    assert by_id["FIXTURE-CAND-B"].status is Status.INVALID
    assert report.status is Status.INVALID
    assert ("MAINTENANCE_CONFLICT", "MAINTENANCE_WINDOW_UNKNOWN") in codes(report)


def test_valid_is_reachable_only_when_nothing_is_unverified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(validator_module, "unverified", lambda: ())
    assert run().status is Status.VALID
    assert run(lambda p, s: p.update(world_id="OTHER")).status is Status.INVALID


def test_the_canonical_constraint_list_is_the_one_in_docs_02() -> None:
    text = (ROOT / "docs" / "02_System_Architecture_Specification.md").read_text(
        encoding="utf-8"
    )
    found = re.search(r"The Validator checks: ([^.]+)\.", text)
    assert found is not None
    names = {
        re.sub(r"[^a-z]+", "_", item.strip()).upper().replace("CONFLICTS", "CONFLICT")
        for item in found.group(1).split(",")
    }
    assert names == {c.value for c in Constraint} == {c.value for c in COVERAGE}
    assert all(reason for _, reason in COVERAGE.values())
    assert unverified()[-1] == "PLAN_DIGEST_INTEGRITY"


# ---- binding, freshness, independence (plan level)


def _snapshot_status(value: str) -> Change:
    return lambda p, s: s["freshness"].update(status=value)


PLAN_LEVEL: list[tuple[str, Change, object, tuple[str, str]]] = [
    (
        "other world",
        lambda p, s: p.update(world_id="OTHER"),
        NOW,
        ("BINDING", "WORLD_MISMATCH"),
    ),
    (
        "other revision",
        lambda p, s: p["source_snapshot"].update(snapshot_revision="x"),
        NOW,
        ("BINDING", "SNAPSHOT_REVISION_MISMATCH"),
    ),
    (
        "other snapshot time",
        lambda p, s: p["source_snapshot"].update(generated_at="2026-10-27T07:59:00Z"),
        NOW,
        ("BINDING", "SNAPSHOT_TIME_MISMATCH"),
    ),
    (
        "other schedule version",
        lambda p, s: p.update(base_schedule_version="schedule-v18"),
        NOW,
        ("BINDING", "SCHEDULE_VERSION_MISMATCH"),
    ),
    (
        "no schedule version",
        lambda p, s: p.update(base_schedule_version=None),
        NOW,
        ("BINDING", "SCHEDULE_VERSION_MISMATCH"),
    ),
    (
        "degraded snapshot",
        _snapshot_status("DEGRADED"),
        NOW,
        ("FRESHNESS", "SNAPSHOT_NOT_FRESH"),
    ),
    (
        "stale snapshot",
        _snapshot_status("STALE"),
        NOW,
        ("FRESHNESS", "SNAPSHOT_NOT_FRESH"),
    ),
    (
        "expired snapshot",
        lambda p, s: None,
        datetime(2026, 10, 27, 8, 5, tzinfo=UTC),
        ("FRESHNESS", "SNAPSHOT_EXPIRED"),
    ),
    (
        "expired plan",
        lambda p, s: p.update(valid_until="2026-10-27T08:02:00Z"),
        NOW,
        ("FRESHNESS", "PLAN_EXPIRED"),
    ),
    (
        "plan from the future",
        lambda p, s: None,
        datetime(2026, 10, 27, 8, 0, 30, tzinfo=UTC),
        ("FRESHNESS", "PLAN_FROM_FUTURE"),
    ),
    (
        "snapshot from the future",
        lambda p, s: None,
        datetime(2026, 10, 27, 7, 59, tzinfo=UTC),
        ("FRESHNESS", "SNAPSHOT_FROM_FUTURE"),
    ),
    (
        "the planner claims to be the validator",
        lambda p, s: p["generation"].update(generator_id=VALIDATOR_ID),
        NOW,
        ("INDEPENDENCE", "SELF_VALIDATION"),
    ),
    (
        "no candidates",
        lambda p, s: p.update(candidate_schedules=[]),
        NOW,
        ("PLAN", "NO_CANDIDATES"),
    ),
    (
        "unknown recommendation",
        lambda p, s: p.update(recommended_candidate_id="NOPE"),
        NOW,
        ("PLAN", "RECOMMENDED_CANDIDATE_UNKNOWN"),
    ),
]


@pytest.mark.parametrize(
    ("change", "now", "expected"),
    [case[1:] for case in PLAN_LEVEL],
    ids=[case[0] for case in PLAN_LEVEL],
)
def test_a_plan_that_does_not_bind_or_is_not_current_is_invalid(
    change: Change, now: object, expected: tuple[str, str]
) -> None:
    report = run(change, now)
    assert report.status is Status.INVALID and expected in codes(report)


# ---- assignment level: infeasible and illegal assignments are rejected


def _set(index: int, **fields: Any) -> Change:
    return lambda p, s: assignments(p)[index].update(fields)


def _equipment(index: int, **fields: Any) -> Change:
    return lambda p, s: s["equipment"][index].update(fields)


def _add(**fields: Any) -> Change:
    def change(plan: Json, snapshot: Json) -> None:
        base = copy.deepcopy(assignments(plan)[1])
        assignments(plan).append(base | fields)

    return change


ON_08 = {"equipment_id": "CNC-5AX-08", "equipment_revision": "equipment-rev-3"}
ASSIGNMENT_LEVEL: list[tuple[str, Change, tuple[str, str]]] = [
    ("unknown lot", _set(0, lot_id="LOT-999"), ("BINDING", "LOT_UNKNOWN")),
    ("stale lot", _set(0, lot_revision="lot-rev-1"), ("BINDING", "LOT_REVISION_STALE")),
    (
        "other visit",
        _set(0, visit_id="VISIT-X"),
        ("ROUTE_PRECEDENCE", "ROUTE_STEP_UNVERIFIED"),
    ),
    (
        "other route",
        _set(0, route_id="ROUTE-X"),
        ("ROUTE_PRECEDENCE", "ROUTE_STEP_UNVERIFIED"),
    ),
    (
        "unknown equipment",
        _set(0, equipment_id="CNC-X"),
        ("BINDING", "EQUIPMENT_UNKNOWN"),
    ),
    (
        "stale equipment",
        _set(0, equipment_revision="r0"),
        ("BINDING", "EQUIPMENT_REVISION_STALE"),
    ),
    ("not eligible", _set(0, **ON_08), ("ELIGIBILITY", "EQUIPMENT_NOT_ELIGIBLE")),
    (
        "in maintenance",
        _equipment(0, maintenance_state="IN_MAINTENANCE"),
        ("MAINTENANCE_CONFLICT", "EQUIPMENT_UNAVAILABLE"),
    ),
    (
        "unavailable",
        _equipment(0, maintenance_state="UNAVAILABLE"),
        ("MAINTENANCE_CONFLICT", "EQUIPMENT_UNAVAILABLE"),
    ),
    (
        "planned maintenance of unknown window",
        _set(1, **ON_08),
        ("MAINTENANCE_CONFLICT", "MAINTENANCE_WINDOW_UNKNOWN"),
    ),
    (
        "empty interval",
        _set(0, end_at="2026-10-27T08:05:00Z"),
        ("PLAN", "INTERVAL_INVALID"),
    ),
    (
        "reversed interval",
        _set(0, end_at="2026-10-27T08:00:00Z"),
        ("PLAN", "INTERVAL_INVALID"),
    ),
    (
        "before the horizon",
        _set(0, start_at="2026-10-27T08:00:00Z"),
        ("PLAN", "OUTSIDE_HORIZON"),
    ),
    (
        "after the horizon",
        _set(1, end_at="2026-10-28T08:00:00Z"),
        ("PLAN", "OUTSIDE_HORIZON"),
    ),
    ("duplicate id", _set(1, assignment_id="A-1"), ("PLAN", "ASSIGNMENT_ID_DUPLICATE")),
    (
        "equipment overlap",
        _set(1, start_at="2026-10-27T08:30:00Z"),
        ("OVERLAPPING_ASSIGNMENTS", "EQUIPMENT_OVERLAP"),
    ),
    (
        "equipment overlap in different batches",
        _set(1, start_at="2026-10-27T08:30:00Z", batch_id="B2"),
        ("OVERLAPPING_ASSIGNMENTS", "EQUIPMENT_OVERLAP"),
    ),
    (
        "one lot in two places",
        _add(
            assignment_id="A-3",
            **ON_08,
            start_at="2026-10-27T10:00:00Z",
            end_at="2026-10-27T10:30:00Z",
        ),
        ("OVERLAPPING_ASSIGNMENTS", "LOT_OVERLAP"),
    ),
    (
        "a step assigned twice",
        _add(
            assignment_id="A-3",
            start_at="2026-10-27T12:00:00Z",
            end_at="2026-10-27T13:00:00Z",
        ),
        ("ROUTE_PRECEDENCE", "LOT_STEP_ASSIGNED_TWICE"),
    ),
]


@pytest.mark.parametrize(
    ("change", "expected"),
    [case[1:] for case in ASSIGNMENT_LEVEL],
    ids=[case[0] for case in ASSIGNMENT_LEVEL],
)
def test_an_infeasible_or_illegal_assignment_is_rejected(
    change: Change, expected: tuple[str, str]
) -> None:
    report = run(change)
    assert report.status is Status.INVALID and expected in codes(report)
    assert report.candidates[0].status is Status.INVALID


def test_touching_intervals_and_one_shared_batch_are_not_overlaps() -> None:
    assert run().status is Status.INCOMPLETE  # A-1 ends exactly when A-2 starts

    def one_batch(plan: Json, snapshot: Json) -> None:
        _set(1, start_at="2026-10-27T08:30:00Z", batch_id="B1")(plan, snapshot)
        _set(0, batch_id="B1")(plan, snapshot)

    report = run(one_batch)
    assert ("OVERLAPPING_ASSIGNMENTS", "EQUIPMENT_OVERLAP") not in codes(report)
    assert "BATCH_CAPACITY" in report.unverified  # batching itself stays unverified


# ---- malformed or unknown input fails closed and is never echoed


def _drop(path: tuple[Any, ...]) -> Change:
    def change(plan: Json, snapshot: Json) -> None:
        node: Any = plan if path[0] == "plan" else snapshot
        for step in path[1:-1]:
            node = node[step]
        del node[path[-1]]

    return change


MALFORMED: list[tuple[str, Change, str]] = [
    (
        "plan: wrong contract",
        lambda p, s: p.update(contract_version="x.v2"),
        "PLAN_MALFORMED",
    ),
    (
        "snapshot: wrong contract",
        lambda p, s: s.update(contract_version="x.v2"),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "plan: naive time",
        lambda p, s: p.update(generated_at="2026-10-27T08:01:00"),
        "PLAN_MALFORMED",
    ),
    (
        "plan: offset time",
        lambda p, s: p.update(valid_until="2026-10-27T11:05:00+03:00"),
        "PLAN_MALFORMED",
    ),
    ("plan: not a time", lambda p, s: p.update(valid_until="soon"), "PLAN_MALFORMED"),
    ("plan: padded id", lambda p, s: p.update(world_id=" PRIMARY"), "PLAN_MALFORMED"),
    (
        "plan: id with inner space",
        lambda p, s: p.update(world_id="A B"),
        "PLAN_MALFORMED",
    ),
    ("plan: id as number", lambda p, s: p.update(world_id=7), "PLAN_MALFORMED"),
    (
        "plan: bad digest",
        lambda p, s: p.update(content_digest="sha256:abc"),
        "PLAN_MALFORMED",
    ),
    (
        "plan: candidates not a list",
        lambda p, s: p.update(candidate_schedules={}),
        "PLAN_MALFORMED",
    ),
    (
        "plan: duplicate candidate",
        lambda p, s: p["candidate_schedules"].append(
            copy.deepcopy(p["candidate_schedules"][0])
        ),
        "PLAN_MALFORMED",
    ),
    ("plan: extra assignment field", _set(0, authority="ACTIVE"), "PLAN_MALFORMED"),
    (
        "plan: missing assignment field",
        lambda p, s: assignments(p)[0].pop("batch_id"),
        "PLAN_MALFORMED",
    ),
    ("plan: batch id not text", _set(0, batch_id=3), "PLAN_MALFORMED"),
    (
        "plan: bad horizon time",
        lambda p, s: p["candidate_schedules"][0]["horizon"].update(start_at=5),
        "PLAN_MALFORMED",
    ),
    (
        "snapshot: duplicate lot",
        lambda p, s: s["lots"].append(copy.deepcopy(s["lots"][0])),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "snapshot: duplicate equipment",
        lambda p, s: s["equipment"].append(copy.deepcopy(s["equipment"][0])),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "snapshot: unknown maintenance state",
        _equipment(0, maintenance_state="SOON"),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "snapshot: unknown freshness",
        _snapshot_status("FRESH-ISH"),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "snapshot: eligible not a list",
        lambda p, s: s["lots"][0].update(eligible_equipment_ids="CNC-5AX-07"),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "snapshot: extra equipment field",
        _equipment(0, capacity=2),
        "SNAPSHOT_MALFORMED",
    ),
    (
        "snapshot: extra top field",
        lambda p, s: s.update(holds=[]),
        "SNAPSHOT_MALFORMED",
    ),
]
MALFORMED += [
    (f"plan: missing {key}", _drop(("plan", key)), "PLAN_MALFORMED")
    for key in (
        "contract_version",
        "recovery_plan_id",
        "world_id",
        "source_snapshot",
        "base_schedule_version",
        "generated_at",
        "valid_until",
        "generation",
        "candidate_schedules",
        "recommended_candidate_id",
        "content_digest",
    )
] + [
    (f"snapshot: missing {key}", _drop(("snapshot", key)), "SNAPSHOT_MALFORMED")
    for key in (
        "contract_version",
        "world_id",
        "snapshot_revision",
        "generated_at",
        "freshness",
        "lots",
        "equipment",
        "current_schedule_version",
    )
]


@pytest.mark.parametrize(
    ("change", "code"),
    [case[1:] for case in MALFORMED],
    ids=[case[0] for case in MALFORMED],
)
def test_malformed_or_unknown_input_is_invalid_without_an_exception(
    change: Change, code: str
) -> None:
    report = run(change)
    assert report.status is Status.INVALID
    assert [v.code for v in report.violations] == [code]
    assert report.candidates == ()


@pytest.mark.parametrize("value", [None, [], "x", 7, 1.5])
def test_a_payload_that_is_not_an_object_is_invalid(value: object) -> None:
    plan, snapshot = inputs()
    assert validate(value, snapshot, now=NOW).violations[0].code == "PLAN_MALFORMED"
    assert validate(plan, value, now=NOW).violations[0].code == "SNAPSHOT_MALFORMED"


@pytest.mark.parametrize(
    "now",
    [
        None,
        "2026-10-27T08:02:00Z",
        datetime(2026, 10, 27, 8, 2),
        datetime(2026, 10, 27, 11, 2, tzinfo=timezone(timedelta(hours=3))),
    ],
)
def test_a_missing_naive_or_non_utc_clock_is_invalid(now: object) -> None:
    report = run(now=now)
    assert report.status is Status.INVALID
    assert [v.code for v in report.violations] == ["CLOCK_INVALID"]


def test_a_rejection_names_a_path_and_never_a_value() -> None:
    report = run(lambda p, s: p.update(world_id="SECRET-WORLD VALUE"))
    assert report.violations[0].subject == "/world_id"
    assert "SECRET" not in repr(report)


# ---- the producer cannot vouch for itself; determinism; no side effects


@pytest.mark.parametrize("claimed", ["REPORTED_VALID", "REPORTED_INVALID", "NOT_RUN"])
def test_the_producers_own_validation_report_is_never_read(claimed: str) -> None:
    def claim(plan: Json, snapshot: Json) -> None:
        for candidate in plan["candidate_schedules"]:
            candidate["validation_result"] = {
                "status": claimed,
                "validator": {"validator_id": "someone", "validator_version": "1"},
                "result_ref": "r",
                "violation_refs": ["v"] if claimed == "REPORTED_INVALID" else [],
                "bound_to": None,
            }

    assert run(claim) == run()

    def claim_and_break(plan: Json, snapshot: Json) -> None:
        claim(plan, snapshot)
        _set(0, **ON_08)(plan, snapshot)

    infeasible = run(claim_and_break)
    assert infeasible.status is Status.INVALID


def test_the_same_input_gives_the_same_report_and_is_not_changed() -> None:
    plan, snapshot = inputs()
    before = (copy.deepcopy(plan), copy.deepcopy(snapshot))
    assert validate(plan, snapshot, now=NOW) == validate(plan, snapshot, now=NOW)
    assert (plan, snapshot) == before


# ---- independence from the planner and from Core


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add((node.module or "").split(".")[0])
    return found


def test_the_validator_imports_only_the_standard_library_and_itself() -> None:
    allowed = set(sys.stdlib_module_names) | {"schedule_validator"}
    files = sorted((SRC / "schedule_validator").glob("*.py"))
    assert len(files) >= 4
    for path in files:
        assert _imports(path) <= allowed, path.name


def test_the_planner_does_not_use_the_validator() -> None:
    for path in sorted((SRC / "manufacturing_scheduler").glob("*.py")):
        assert "schedule_validator" not in _imports(path), path.name
