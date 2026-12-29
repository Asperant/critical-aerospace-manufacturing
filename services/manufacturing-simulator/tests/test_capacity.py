"""WP-SIM-008 source-level capacity run.

The facilities here are small test fixtures. Naming a workload profile on one
checks the binding only: these tests run no WP-NORMAL/WP-STRESS world, perform no
>=250,000-event run and produce no BENCH-CAP-WORLD evidence.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import manufacturing_simulator.capacity as module
import pytest
from manufacturing_simulator import edd, fifo, static_priority
from manufacturing_simulator.capacity import (
    COUNTERS,
    CapacityRunSpec,
    Disposition,
    RunStatus,
    WorkloadProfileRef,
    provider_identity,
    run_capacity,
)
from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.errors import (
    InvalidConfigurationError,
    InvalidSeedError,
)
from manufacturing_simulator.operations import (
    EquipmentSpec,
    FacilityConfig,
    OperationalFacility,
)
from manufacturing_simulator.operations.states import IllegalTransition
from ops_fixtures import config

PROFILES = Path(__file__).resolve().parents[3] / "tools/profiles"
QUIET = config(lots=6)
FAILING = replace(
    QUIET,
    equipment=(
        EquipmentSpec("M1", ("MILL",), mtbf=60, mttr=9),
        EquipmentSpec("M2", ("MILL",), mtbf=70, mttr=8),
        EquipmentSpec("INS1", ("INSPECT",)),
    ),
)


def spec(facility: FacilityConfig = QUIET, **changes: Any) -> CapacityRunSpec:
    fields: dict[str, Any] = {
        "facility": facility,
        "provider": fifo(),
        "seed": 7,
        "scenario_id": "capacity-fixture",
        "scenario_version": "1",
        "simulator_version": "opsem-1",
        "time_unit": TimeUnit.MICROSECOND,
        "horizon": 3000,
        "max_events": 100_000,
        "expected_equipment": len(getattr(facility, "equipment", ())),
        "expected_lots": len(getattr(facility, "lots", ())),
        "workload_profile": None,
    }
    return CapacityRunSpec(**(fields | changes))


def test_the_same_input_replays_bit_identically() -> None:
    first, second = run_capacity(spec(FAILING)), run_capacity(spec(FAILING))
    assert first == second
    record = first.to_record()
    assert json.loads(json.dumps(record, sort_keys=True)) == record
    assert first.event_sequence_sha256 and first.final_state_sha256
    for digest in (
        first.config_sha256,
        first.event_sequence_sha256,
        first.final_state_sha256,
    ):
        assert digest is not None and len(digest) == len("sha256:") + 64
        assert digest.startswith("sha256:")


def test_every_changed_input_changes_the_identity() -> None:
    base = run_capacity(spec(FAILING))
    other_seed = run_capacity(spec(FAILING, seed=8))
    more_lots = config(lots=7)
    bigger = run_capacity(spec(replace(FAILING, lots=more_lots.lots)))
    assert other_seed.config_sha256 == base.config_sha256
    assert other_seed.event_sequence_sha256 != base.event_sequence_sha256
    assert other_seed.final_state_sha256 != base.final_state_sha256
    assert bigger.config_sha256 != base.config_sha256
    assert bigger.event_sequence_sha256 != base.event_sequence_sha256
    assert (other_seed.seed, bigger.configured_lots) == (8, 7)


def test_the_result_carries_the_world_scenario_and_config_identity() -> None:
    result = run_capacity(spec(scenario_id="id-1", scenario_version="v9", seed=11))
    assert result.config_sha256 == QUIET.digest()
    assert (result.world_id, result.scenario_id, result.scenario_version) == (
        QUIET.world_id,
        "id-1",
        "v9",
    )
    assert (result.seed, result.simulator_version, result.horizon) == (
        11,
        "opsem-1",
        3000,
    )
    identity = result.to_record()["identity"]
    assert identity["world_id"] == QUIET.world_id
    assert identity["config_sha256"] == QUIET.digest()


def test_observed_scale_is_read_from_the_run_not_the_declaration() -> None:
    result = run_capacity(spec())
    assert (result.configured_equipment, result.configured_lots) == (3, 6)
    assert (result.observed_equipment, result.observed_lots) == (3, 6)
    assert result.lots_by_lifecycle == {"COMPLETED": 6}
    assert result.status is RunStatus.COMPLETED
    assert result.termination == "QUEUE_EMPTY"
    assert result.queue_depth == 0 and not result.event_bound_met


def test_a_run_that_ends_early_at_the_horizon_is_reported_as_such() -> None:
    result = run_capacity(spec(FAILING, horizon=50))
    assert result.status is RunStatus.COMPLETED
    assert result.termination == "HORIZON_REACHED"
    assert result.queue_depth > 0 and result.clock_now <= 50
    assert result.events_processed < 100_000 and not result.event_bound_met
    assert result.lots_by_lifecycle != {"COMPLETED": 6}


def test_exhausting_the_event_bound_is_distinct_from_completion() -> None:
    result = run_capacity(spec(max_events=5))
    assert result.status is RunStatus.BOUND_REACHED
    assert result.termination == "EVENT_LIMIT_REACHED"
    assert result.events_processed == 5 and result.event_bound_met
    assert result.queue_depth > 0
    # A bounded run still has identities; they describe those 5 events only.
    assert result.event_sequence_sha256 and result.final_state_sha256
    assert result.event_sequence_sha256 != run_capacity(spec()).event_sequence_sha256


def test_the_invalid_transition_basis_states_exactly_what_it_covers() -> None:
    result = run_capacity(spec())
    invalid = result.counter("invalid_transitions")
    assert (invalid.disposition, invalid.value) == (Disposition.PASS, 0)
    basis = invalid.basis
    # Scoped to the edges this Simulator run actually checks through states.check.
    for covered in ("lot lifecycle", "lot execution", "equipment availability"):
        assert covered in basis
    assert "states.check" in basis
    assert f"{result.events_processed} processed events" in basis
    # And explicit about what it does not cover or establish.
    assert "health and lot hold changes are not edge-checked and are not covered" in (
        basis
    )
    assert "does not establish the Core+Simulator+Twin NFR-CAP-002 result" in basis
    assert "every state change" not in basis


def test_a_bound_reached_run_never_reports_a_zero_invalid_transition_count() -> None:
    for bound in (1, 5, 40, 74):
        result = run_capacity(spec(max_events=bound))
        assert result.status is RunStatus.BOUND_REACHED, bound
        assert result.queue_depth > 0
        for item in result.counters:
            assert item.disposition is Disposition.NOT_MEASURED, (bound, item.name)
            assert item.value is None
        assert "not observed" in result.counter("invalid_transitions").basis


def test_a_finished_run_is_measured_whatever_its_bound() -> None:
    # 75 events empty the queue: the queue-empty ending takes precedence over the bound.
    exact = run_capacity(spec(max_events=75))
    assert exact.status is RunStatus.COMPLETED and exact.event_bound_met
    assert exact.counter("invalid_transitions").disposition is Disposition.PASS
    horizon = run_capacity(spec(FAILING, horizon=50))
    assert horizon.termination == "HORIZON_REACHED"
    invalid = horizon.counter("invalid_transitions")
    assert (invalid.disposition, invalid.value) == (Disposition.PASS, 0)


def test_an_illegal_transition_inside_a_bounded_run_is_still_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inject(monkeypatch, IllegalTransition("LOT", "COMPLETED", "RELEASED"), 4)
    result = run_capacity(spec(max_events=20))
    assert result.status is RunStatus.FAILED
    invalid = result.counter("invalid_transitions")
    assert (invalid.disposition, invalid.value) == (Disposition.FAIL, 1)


def test_only_provable_counters_are_measured_and_the_rest_fail_closed() -> None:
    result = run_capacity(spec())
    assert tuple(item.name for item in result.counters) == COUNTERS
    invalid = result.counter("invalid_transitions")
    assert (invalid.disposition, invalid.value) == (Disposition.PASS, 0)
    assert "states.check" in invalid.basis
    for name in ("corruption", "cross_world_leakage", "out_of_memory"):
        item = result.counter(name)
        assert item.disposition is Disposition.NOT_MEASURED
        assert item.value is None and item.basis  # never read as zero
    for item in result.counters:
        assert (item.value is None) == (item.disposition is Disposition.NOT_MEASURED)
    record = result.to_record()
    assert record["record_class"] == "RAW_UNACCEPTED"
    assert record["provenance"] == "SIMULATION"


def inject(monkeypatch: pytest.MonkeyPatch, error: BaseException, after: int) -> None:
    """Make the ``after``-th handled event raise ``error``."""

    class Faulty(OperationalFacility):
        def handlers(self) -> dict[str, Any]:
            seen = 0

            def wrap(inner: Any) -> Any:
                def handler(event: Any, context: Any) -> None:
                    nonlocal seen
                    seen += 1
                    if seen == after:
                        raise error
                    inner(event, context)

                return handler

            return {kind: wrap(h) for kind, h in super().handlers().items()}

    monkeypatch.setattr(module, "OperationalFacility", Faulty)


def test_an_illegal_transition_is_counted_and_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inject(monkeypatch, IllegalTransition("LOT", "COMPLETED", "RELEASED"), 4)
    result = run_capacity(spec())
    assert result.status is RunStatus.FAILED and result.termination == "HANDLER_FAILED"
    assert result.failure is not None and result.failure["cause"] == "IllegalTransition"
    assert result.events_processed == 3
    invalid = result.counter("invalid_transitions")
    assert (invalid.disposition, invalid.value) == (Disposition.FAIL, 1)
    assert result.counter("out_of_memory").disposition is Disposition.NOT_MEASURED
    # A partial run has no comparable identity.
    assert result.event_sequence_sha256 is None and result.final_state_sha256 is None


def test_an_in_process_memory_error_is_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inject(monkeypatch, MemoryError(), 2)
    result = run_capacity(spec())
    assert result.status is RunStatus.FAILED
    memory = result.counter("out_of_memory")
    assert (memory.disposition, memory.value) == (Disposition.FAIL, 1)
    assert result.counter("invalid_transitions").disposition is Disposition.NOT_MEASURED


def test_any_other_handler_failure_measures_no_counter_as_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inject(monkeypatch, RuntimeError("boom"), 3)
    result = run_capacity(spec())
    assert result.status is RunStatus.FAILED
    assert result.failure is not None and result.failure["cause"] == "RuntimeError"
    assert {item.disposition for item in result.counters} == {Disposition.NOT_MEASURED}
    assert all(item.value is None for item in result.counters)
    assert result.to_record()["run"]["failure"]["event_sequence"] > 0


def test_an_interrupt_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    inject(monkeypatch, KeyboardInterrupt(), 2)
    with pytest.raises(KeyboardInterrupt):
        run_capacity(spec())


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        (
            {"facility": "facility", "expected_equipment": 1, "expected_lots": 1},
            InvalidConfigurationError,
        ),
        ({"provider": object()}, InvalidConfigurationError),
        ({"provider": None}, InvalidConfigurationError),
        ({"seed": -1}, InvalidSeedError),
        ({"seed": True}, InvalidSeedError),
        ({"seed": 1.5}, InvalidSeedError),
        ({"seed": "7"}, InvalidSeedError),
        ({"scenario_id": ""}, InvalidConfigurationError),
        ({"scenario_id": " id"}, InvalidConfigurationError),
        ({"scenario_version": None}, InvalidConfigurationError),
        ({"simulator_version": " "}, InvalidConfigurationError),
        ({"time_unit": "us"}, InvalidConfigurationError),
        ({"horizon": 0}, InvalidConfigurationError),
        ({"horizon": True}, InvalidConfigurationError),
        ({"horizon": 1.5}, InvalidConfigurationError),
        ({"max_events": 0}, InvalidConfigurationError),
        ({"max_events": -5}, InvalidConfigurationError),
        ({"max_events": True}, InvalidConfigurationError),
        ({"max_events": None}, InvalidConfigurationError),
        ({"expected_equipment": 4}, InvalidConfigurationError),
        ({"expected_lots": 5}, InvalidConfigurationError),
        ({"expected_equipment": 0}, InvalidConfigurationError),
        ({"expected_lots": True}, InvalidConfigurationError),
    ],
)
def test_malformed_input_is_rejected_before_any_world_is_built(
    changes: dict[str, Any],
    error: type[Exception],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def built(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a world was built for invalid input")

    monkeypatch.setattr(module, "OperationalFacility", built)
    with pytest.raises(error):
        spec(**changes)


def test_the_runner_accepts_nothing_but_a_validated_spec() -> None:
    for value in (None, "spec", {"seed": 7}):
        with pytest.raises(InvalidConfigurationError, match="CapacityRunSpec"):
            run_capacity(value)  # type: ignore[arg-type]


def test_no_workload_is_chosen_for_the_caller() -> None:
    fields = set(CapacityRunSpec.__dataclass_fields__)
    assert fields == {
        "facility",
        "provider",
        "seed",
        "scenario_id",
        "scenario_version",
        "simulator_version",
        "time_unit",
        "horizon",
        "max_events",
        "expected_equipment",
        "expected_lots",
        "workload_profile",
    }
    assert all(
        field.default is field.default_factory  # both MISSING: no default anywhere
        for field in CapacityRunSpec.__dataclass_fields__.values()
    )


def test_a_memory_error_from_the_run_path_is_classified_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise MemoryError()

    # Raised by Kernel.run itself, not inside a handler, so it is not wrapped.
    monkeypatch.setattr(module.Kernel, "run", broken)
    result = run_capacity(spec())
    assert result.status is RunStatus.FAILED and result.termination == "MEMORY_ERROR"
    assert result.failure == {
        "cause": "MemoryError",
        "event_kind": None,
        "event_sequence": None,
        "event_time": None,
    }
    memory = result.counter("out_of_memory")
    assert (memory.disposition, memory.value) == (Disposition.FAIL, 1)
    assert result.counter("invalid_transitions").disposition is Disposition.NOT_MEASURED
    assert result.event_sequence_sha256 is None and result.final_state_sha256 is None
    for name in ("corruption", "cross_world_leakage"):
        assert result.counter(name).disposition is Disposition.NOT_MEASURED
    # The cgroup case stays outside the record: nothing here claims to see a kill.
    assert "cgroup" not in memory.basis


def test_the_two_memory_error_paths_are_distinguishable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inject(monkeypatch, MemoryError(), 2)
    in_handler = run_capacity(spec())
    assert in_handler.termination == "HANDLER_FAILED"
    assert in_handler.failure is not None and in_handler.failure["event_kind"]
    assert in_handler.counter("out_of_memory").disposition is Disposition.FAIL


def profiles_copy(tmp_path: Path, **changes: Any) -> Path:
    """The repository's schema and records, with WP-STRESS altered."""
    root = tmp_path / "profiles"
    for name in ("records", "schemas"):
        shutil.copytree(PROFILES / name, root / name)
    target = root / "records/WP-STRESS.json"
    record = json.loads(target.read_text(encoding="utf-8")) | changes
    target.write_text(json.dumps(record), encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("profile_id", "tools", "lots"),
    [("WP-SMALL", 25, 200), ("WP-NORMAL", 100, 1000), ("WP-STRESS", 200, 2000)],
)
def test_a_canonical_profile_is_recorded_beside_the_counts_without_a_verdict(
    profile_id: str, tools: int, lots: int
) -> None:
    ref = WorkloadProfileRef(profile_id, PROFILES)
    record = run_capacity(spec(workload_profile=ref)).to_record()
    bound = record["workload_profile"]
    assert (bound["id"], bound["approximate"]) == (profile_id, True)
    assert bound["schema_version"] == "cap.workload-profile/v1"
    # A 3-equipment / 6-lot fixture stays visibly unlike the profile it names.
    assert bound["comparison"] == {
        "tools": {
            "profile": tools,
            "configured_equipment": 3,
            "observed_equipment": 3,
        },
        "active_lots": {"profile": lots, "configured_lots": 6, "observed_lots": 6},
    }
    assert record["record_class"] == "RAW_UNACCEPTED"
    assert json.loads(json.dumps(record, sort_keys=True)) == record


def test_the_profile_changes_the_record_identity_and_never_the_run() -> None:
    unbound = run_capacity(spec(FAILING))
    normal_ref = WorkloadProfileRef("WP-NORMAL", PROFILES)
    stress_ref = WorkloadProfileRef("WP-STRESS", PROFILES)
    normal = run_capacity(spec(FAILING, workload_profile=normal_ref))
    stress = run_capacity(spec(FAILING, workload_profile=stress_ref))
    assert unbound.to_record()["workload_profile"] is None
    assert replace(normal, workload_profile=None) == unbound
    assert replace(stress, workload_profile=None) == unbound
    one, two = (r.to_record()["workload_profile"] for r in (normal, stress))
    assert one["record_sha256"] != two["record_sha256"]
    assert one["schema_sha256"] == two["schema_sha256"]
    again = run_capacity(spec(FAILING, workload_profile=normal_ref))
    assert again.to_record() == normal.to_record()


def test_changed_profile_data_changes_the_recorded_digest(tmp_path: Path) -> None:
    composition = {"tools": 3, "active_lots": 6, "approximate": True}
    ref = WorkloadProfileRef(
        "WP-STRESS", profiles_copy(tmp_path, composition=composition)
    )
    original = WorkloadProfileRef("WP-STRESS", PROFILES).load()
    altered = ref.load()
    assert (altered.tools, altered.active_lots) == (3, 6)
    assert altered.record_sha256 != original.record_sha256
    # Equal counts on an altered record still accept nothing.
    record = run_capacity(spec(workload_profile=ref)).to_record()
    assert record["record_class"] == "RAW_UNACCEPTED"


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "RETIRED"},
        {"status": "DRAFT"},
        {"id": "WP-NORMAL"},
        {"schema": "cap.workload-profile/v2"},
        {"kind": "SCHEDULER"},
        {"composition": {"tools": 200, "approximate": True}},
        {"composition": {"tools": "200", "active_lots": 2000, "approximate": True}},
        {"composition": {"tools": 200, "active_lots": 2000, "approximate": False}},
        {"unexpected": 1},
    ],
)
def test_a_retired_mismatched_or_malformed_record_is_rejected(
    changes: dict[str, Any], tmp_path: Path
) -> None:
    ref = WorkloadProfileRef("WP-STRESS", profiles_copy(tmp_path, **changes))
    with pytest.raises(InvalidConfigurationError):
        spec(workload_profile=ref)


@pytest.mark.parametrize(
    "ref",
    [
        "WP-STRESS",
        WorkloadProfileRef("WP-HUGE", PROFILES),
        WorkloadProfileRef("SP-STRESS", PROFILES),
        WorkloadProfileRef("HP-X", PROFILES),
        WorkloadProfileRef("../records/WP-STRESS", PROFILES),
        WorkloadProfileRef("", PROFILES),
        WorkloadProfileRef("WP-STRESS", PROFILES / "absent"),
        WorkloadProfileRef("WP-STRESS", str(PROFILES)),  # type: ignore[arg-type]
    ],
)
def test_an_unresolvable_profile_reference_is_rejected(ref: Any) -> None:
    with pytest.raises(InvalidConfigurationError):
        spec(workload_profile=ref)


@pytest.mark.parametrize("content", [b"not json", b"[]", b"\xff\xfe{}"])
def test_an_unparsable_record_is_rejected(content: bytes, tmp_path: Path) -> None:
    root = profiles_copy(tmp_path)
    (root / "records/WP-STRESS.json").write_bytes(content)
    with pytest.raises(InvalidConfigurationError):
        spec(workload_profile=WorkloadProfileRef("WP-STRESS", root))


def test_a_record_retired_after_validation_is_rejected_at_run_time(
    tmp_path: Path,
) -> None:
    root = profiles_copy(tmp_path)
    checked = spec(workload_profile=WorkloadProfileRef("WP-STRESS", root))
    target = root / "records/WP-STRESS.json"
    record = json.loads(target.read_text(encoding="utf-8")) | {"status": "RETIRED"}
    target.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(InvalidConfigurationError, match="canonical"):
        run_capacity(checked)


def test_an_interrupt_from_the_run_path_is_not_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def interrupted(*_args: Any, **_kwargs: Any) -> None:
        raise KeyboardInterrupt()

    monkeypatch.setattr(module.Kernel, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_capacity(spec())


def test_the_provider_rule_identity_is_recorded_exactly() -> None:
    seen: dict[tuple[str, str], str] = {}
    for provider in (fifo(), edd(), static_priority()):
        result = run_capacity(spec(provider=provider))
        identity = (result.provider_rule_id, result.provider_rule_version)
        assert identity == (provider.rule_id, provider.rule_version)
        record = result.to_record()["identity"]
        assert (record["provider_rule_id"], record["provider_rule_version"]) == identity
        seen[identity] = result.event_sequence_sha256 or ""
    assert len(seen) == 3  # three providers, three distinct recorded identities
    assert len(set(seen.values())) >= 2  # and their dispatch really differed


class Decider:
    """A minimal external decider; the version is part of its identity."""

    def __init__(self, version: str) -> None:
        self._version = version

    @property
    def rule_id(self) -> str:
        return "test-decider"

    @property
    def rule_version(self) -> str:
        return self._version

    def decide(self, request: Any) -> None:
        return None


def test_two_versions_of_one_rule_are_two_run_identities() -> None:
    one, two = (run_capacity(spec(provider=Decider(v))) for v in ("1", "2"))
    assert (one.provider_rule_id, one.provider_rule_version) == ("test-decider", "1")
    assert two.provider_rule_version == "2"
    assert one.to_record()["identity"] != two.to_record()["identity"]


class Raising:
    @property
    def rule_id(self) -> str:
        raise RuntimeError("no identity")

    rule_version = "1"

    def decide(self, request: Any) -> None:
        return None


class NotCallable:
    rule_id = "x"
    rule_version = "1"
    decide = "not callable"


class Typed:
    def __init__(self, rule_id: Any, rule_version: Any) -> None:
        self.rule_id, self.rule_version = rule_id, rule_version

    def decide(self, request: Any) -> None:
        return None


@pytest.mark.parametrize(
    "provider",
    [
        object(),
        None,
        "fifo",
        Raising(),
        NotCallable(),
        Typed("", "1"),
        Typed("id", ""),
        Typed(" id", "1"),
        Typed("id", "1 "),
        Typed(None, "1"),
        Typed("id", None),
        Typed(1, "1"),
        Typed("id", 1),
    ],
    ids=[
        "bare-object",
        "none",
        "string",
        "identity-raises",
        "decide-not-callable",
        "blank-id",
        "blank-version",
        "id-with-space",
        "version-with-space",
        "id-none",
        "version-none",
        "id-int",
        "version-int",
    ],
)
def test_a_malformed_provider_is_rejected_before_a_world_is_built(
    provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def built(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a world was built for an invalid provider")

    monkeypatch.setattr(module, "OperationalFacility", built)
    with pytest.raises(InvalidConfigurationError):
        provider_identity(provider)
    with pytest.raises(InvalidConfigurationError):
        spec(provider=provider)


def test_a_provider_that_changes_after_validation_is_rejected_at_run_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Typed("id", "1")
    checked = spec(provider=provider)
    provider.rule_version = ""

    def built(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a world was built for an invalid provider")

    monkeypatch.setattr(module, "OperationalFacility", built)
    with pytest.raises(InvalidConfigurationError):
        run_capacity(checked)
