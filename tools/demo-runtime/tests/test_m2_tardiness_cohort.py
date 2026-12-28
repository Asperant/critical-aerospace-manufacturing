"""WP-SIM-007 opt-in multi-lot M2 tardiness cohort producer tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TypeVar, cast

import pytest
from ai_intelligence.predictive.history_v3 import (
    load_history_v3_export,
    m2_binding_gaps,
)
from cap_demo_runtime import m2_cohort_export
from cap_demo_runtime.core_history_export import (
    export_core_bound_component_history,
    export_core_bound_m2_tardiness_cohort,
)
from cap_demo_runtime.core_history_export_cli import write_bundle
from cap_demo_runtime.core_history_scenario import (
    component_history_scenario_from_core_snapshot,
    m2_tardiness_cohort_scenario_from_core_snapshot,
)
from cap_demo_runtime.history_seed import (
    DEFAULT_M2_TARDINESS_COHORTS,
    ensure_m2_tardiness_cohort_seed_if_enabled,
    IndependentHistoryCohortSpec,
    m2_tardiness_cohort_entities,
    M2TardinessCohortSpec,
    TARDINESS_COHORT_SEED_ENV,
)
from manufacturing_core.domain import (
    Entity,
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductFamily,
    ProductionOrderWithFamily,
    RouteVisit,
    SerializedComponent,
)
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_simulator.scenario_library import SEED_SET_REGISTRY, SeedSet

EntityModel = TypeVar("EntityModel", bound=Entity)

SEEDS = SEED_SET_REGISTRY.get("operational-development", "1.0.0")
ONE_SEED = SeedSet("single-development", "1.0.0", (7,))


class _Repo:
    def __init__(self, entities: list[Entity]) -> None:
        self.entities = {(type(item), item.id): item for item in entities}

    def get(self, model: type[EntityModel], identity: str) -> EntityModel | None:
        return cast(EntityModel | None, self.entities.get((model, identity)))

    def begin_consistent_read(self) -> None:
        return None

    def lots_for_order(self, order_id: str) -> tuple[Lot, ...]:
        return tuple(
            item
            for item in self.entities.values()
            if isinstance(item, Lot) and item.order_id == order_id
        )

    def components_for_lot(self, lot_id: str) -> tuple[SerializedComponent, ...]:
        return tuple(
            item
            for item in self.entities.values()
            if isinstance(item, SerializedComponent) and item.lot_id == lot_id
        )


class _Source:
    """Real Core snapshot query over in-memory entities."""

    def __init__(self, repo: _Repo, *, change_after_first: bool = False) -> None:
        self.repo = repo
        self.change_after_first = change_after_first
        self.requests: list[SimulatorIdentitySnapshotRequestV1] = []

    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1:
        self.requests.append(request)
        if self.change_after_first and len(self.requests) == 2:
            for key, item in list(self.repo.entities.items()):
                if isinstance(item, Lot):
                    self.repo.entities[key] = item.model_copy(
                        update={"revision": "lot-r2"}
                    )
        return query_simulator_identity_snapshot_v1(
            cast(CoreRepository, self.repo), request
        )

    def close(self) -> None:
        return None


def _order(prefix: str, *, lots: int = 3, visits: int = 2) -> list[Entity]:
    route_id = f"{prefix}-ROUTE"
    entities: list[Entity] = [
        ProductFamily(id=f"{prefix}-FAMILY", revision="family-r1"),
        Equipment(id=f"{prefix}-CNC", revision="equipment-r1"),
        ManufacturingRoute(
            id=route_id,
            revision="route-r1",
            visits=tuple(
                RouteVisit(
                    id=f"{prefix}-VISIT-{n}",
                    revision="visit-r1",
                    route_id=route_id,
                    operation_class_id="ROUGH-MACHINING",
                    equipment_id=f"{prefix}-CNC",
                )
                for n in range(1, visits + 1)
            ),
        ),
        ProductionOrderWithFamily(
            id=f"{prefix}-ORDER",
            revision="order-r1",
            route_id=route_id,
            product_family_id=f"{prefix}-FAMILY",
        ),
    ]
    for n in range(1, lots + 1):
        lot_id = f"{prefix}-LOT-{n}"
        entities.append(Lot(id=lot_id, revision="lot-r1", order_id=f"{prefix}-ORDER"))
        entities.append(
            SerializedComponent(
                id=f"{lot_id}-COMP", revision="component-r1", lot_id=lot_id
            )
        )
    return entities


def _export(source: _Source, seed_set: SeedSet = SEEDS) -> dict[str, Any]:
    return export_core_bound_m2_tardiness_cohort(
        seed_set,
        core_order_id="T-ORDER",
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=source,
    )


def _ticks(records: list[dict[str, Any]], seed: int, kind: str) -> dict[str, int]:
    return {
        record["event"]["attributes"]["lot_id"]: record["simulation_time"]["tick"]
        for record in records
        if record["seed"] == seed and record["event"]["kind"] == kind
    }


@pytest.mark.parametrize(("lots", "visits"), [(3, 1), (3, 2), (5, 3)])
def test_completion_ticks_yield_late_and_on_time_lots_for_every_seed(
    lots: int, visits: int
) -> None:
    bundle = _export(_Source(_Repo(_order("T", lots=lots, visits=visits))))
    records = bundle["records"]
    tight = ("T-LOT-1", "T-LOT-2")
    slack = tuple(f"T-LOT-{n}" for n in range(3, lots + 1))

    assert bundle["core_binding_status"] == "BOUND"
    assert bundle["oracle_data_included"] is False
    assert [run["seed"] for run in bundle["runs"]] == list(SEEDS.seeds)
    for seed in SEEDS.seeds:
        due = {
            record["event"]["attributes"]["lot_id"]: record["event"]["attributes"][
                "due_at"
            ]
            for record in records
            if record["seed"] == seed and record["event"]["kind"] == "LOT_RELEASED"
        }
        completed = _ticks(records, seed, "LOT_COMPLETED")
        assert set(due) == set(completed) == {*tight, *slack}
        assert {due[lot] for lot in tight} == {visits * 3}
        assert {due[lot] for lot in slack} == {lots * visits * 5}
        assert any(completed[lot] > due[lot] for lot in tight)
        assert all(completed[lot] <= due[lot] for lot in slack)


def test_lots_release_together_and_contend_for_the_shared_equipment() -> None:
    bundle = _export(_Source(_Repo(_order("T"))))

    for seed in SEEDS.seeds:
        records = [r for r in bundle["records"] if r["seed"] == seed]
        assert set(_ticks(records, seed, "LOT_RELEASED").values()) == {0}
        # Follow the single machine: it never runs two lots, and others wait.
        busy_with: str | None = None
        waiting: set[str] = set()
        contended = False
        for record in records:
            kind = record["event"]["kind"]
            attributes = record["event"]["attributes"]
            if kind == "LOT_QUEUED":
                waiting.add(attributes["lot_id"])
            elif kind == "DISPATCH_STARTED":
                assert busy_with is None
                assert attributes["machine_id"] == "T-CNC"
                busy_with = attributes["lot_id"]
                waiting.discard(attributes["lot_id"])
                contended = contended or bool(waiting)
            elif kind == "PROCESS_COMPLETED":
                assert attributes["lot_id"] == busy_with
                busy_with = None
        assert contended


def test_only_release_events_carry_configured_deadlines_and_no_labels() -> None:
    bundle = _export(_Source(_Repo(_order("T"))), ONE_SEED)

    for record in bundle["records"]:
        attributes = record["event"]["attributes"]
        if record["event"]["kind"] == "LOT_RELEASED":
            assert type(attributes["due_at"]) is int
            assert attributes["due_at_source"] == "SIMULATOR_SCENARIO_CONFIG"
        else:
            assert "due_at" not in attributes
            assert "due_at_source" not in attributes
        assert not any("tard" in key or "label" in key for key in attributes)


def test_replay_is_identical_and_export_round_trips_through_v3_reader(
    tmp_path: Path,
) -> None:
    first = _export(_Source(_Repo(_order("T"))))
    second = _export(_Source(_Repo(_order("T"))))

    assert first == second
    assert first["scenario"]["scenario_id"] == "core-bound-m2-tardiness-cohort"
    assert first["scenario"]["scenario_version"] == "1.0.0"
    write_bundle(first, tmp_path / "out")
    loaded = load_history_v3_export(tmp_path / "out")
    assert m2_binding_gaps(loaded) == ()


def test_horizon_grows_past_the_slack_deadline() -> None:
    source = _Source(_Repo(_order("T", lots=121, visits=1)))
    snapshot = source.query(
        SimulatorIdentitySnapshotRequestV1(
            contract_version="core.simulator-identity-snapshot.v1",
            order_id="T-ORDER",
            world_id="TEST-WORLD",
            simulation_run_id="probe",
            branch_id="PRIMARY",
        )
    )
    scenario = m2_tardiness_cohort_scenario_from_core_snapshot(snapshot)

    assert max(lot.due_at for lot in scenario.facility.lots) == 605
    assert scenario.horizon == 606


@pytest.mark.parametrize("lots", [1, 2])
def test_too_few_lots_fail_before_any_run_is_prepared(lots: int) -> None:
    source = _Source(_Repo(_order("T", lots=lots)))

    with pytest.raises(ValueError, match=f"at least 3 canonical lots.*has {lots}"):
        _export(source)

    assert len(source.requests) == 1


def test_lot_without_components_fails_closed() -> None:
    repo = _Repo(_order("T"))
    del repo.entities[(SerializedComponent, "T-LOT-3-COMP")]

    with pytest.raises(ValueError, match="serialized components in every lot"):
        _export(_Source(repo))


def test_core_revision_change_fails_the_recheck() -> None:
    source = _Source(_Repo(_order("T")), change_after_first=True)

    with pytest.raises(ValueError, match="identity facts changed"):
        _export(source)

    assert len(source.requests) == 2


def test_existing_component_history_keeps_its_identity_and_inputs() -> None:
    source = _Source(_Repo(_order("T")))
    bundle = export_core_bound_component_history(
        ONE_SEED,
        core_order_id="T-ORDER",
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=source,
    )
    scenario = component_history_scenario_from_core_snapshot(
        source.query(source.requests[0])
    )

    assert bundle["scenario"]["scenario_id"] == "core-bound-component-history"
    assert scenario.family == "component-follows-canonical-lot-route-v1"
    assert scenario.horizon == 600
    assert {lot.due_at for lot in scenario.facility.lots} == {599}
    assert all(
        "due_at" not in record["event"]["attributes"] for record in bundle["records"]
    )


def _cohort_specs() -> tuple[IndependentHistoryCohortSpec, ...]:
    return tuple(
        IndependentHistoryCohortSpec(
            cohort_index=n,
            family_id=f"C{n}-FAMILY",
            equipment_id=f"C{n}-CNC",
            route_id=f"C{n}-ROUTE",
            visit_ids=(f"C{n}-VISIT-1",),
            order_id=f"C{n}-ORDER",
            lot_id=f"C{n}-LOT-1",
            component_ids=(f"C{n}-LOT-1-COMP",),
        )
        for n in range(1, 6)
    )


def _cohort_source(*, lots: int = 3) -> _Source:
    return _Source(
        _Repo([item for n in range(1, 6) for item in _order(f"C{n}", lots=lots)])
    )


def _m2_cohort_source(
    specs: tuple[M2TardinessCohortSpec, ...], *, lots: int = 3
) -> _Source:
    entities = list(m2_tardiness_cohort_entities(specs))
    if lots < 3:
        allowed_lots = {
            lot_id for spec in specs for lot_id in spec.lot_ids[:lots]
        }

        def is_allowed(item: Entity) -> bool:
            if isinstance(item, Lot):
                return item.id in allowed_lots
            if isinstance(item, SerializedComponent):
                return item.lot_id in allowed_lots
            return True

        entities = [item for item in entities if is_allowed(item)]
    return _Source(_Repo(entities))


def _cohort_scenario_ids(profile: str | None) -> set[str]:
    options: dict[str, Any] = {} if profile is None else {"profile": profile}
    report = m2_cohort_export.export_independent_m2_cohort_bundles(
        ONE_SEED,
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=_cohort_source(),
        cohorts=_cohort_specs(),
        **options,
    )
    return {item.bundle["scenario"]["scenario_id"] for item in report.cohorts}


def test_cohort_profile_is_opt_in() -> None:
    assert _cohort_scenario_ids(None) == {"core-bound-component-history"}
    assert _cohort_scenario_ids("m2-tardiness-cohort") == {
        "core-bound-m2-tardiness-cohort"
    }
    with pytest.raises(ValueError, match="unknown M2 cohort profile"):
        _cohort_scenario_ids("nope")


def test_cli_rejects_one_lot_orders_without_writing_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    specs = DEFAULT_M2_TARDINESS_COHORTS[:5]
    source = _m2_cohort_source(specs, lots=1)
    monkeypatch.setattr(
        m2_cohort_export, "DEFAULT_M2_TARDINESS_COHORTS", specs
    )
    monkeypatch.setattr(
        m2_cohort_export, "CoreIdentitySnapshotHttpSource", lambda **_: source
    )
    monkeypatch.setattr(
        m2_cohort_export, "simulator_identity_core_credentials", lambda: None
    )
    output = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "m2_cohort_export",
            "--profile",
            "m2-tardiness-cohort",
            "--cohort-count",
            "5",
            "--output-root",
            str(output),
        ],
    )

    with pytest.raises(SystemExit) as exit_info:
        m2_cohort_export.main()

    assert exit_info.value.code == 2
    assert f"Core order {specs[0].order_id} has 1" in capsys.readouterr().err
    assert not output.exists()


def test_cli_exports_dedicated_m2_cohorts_for_the_tardiness_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    specs = DEFAULT_M2_TARDINESS_COHORTS[:5]
    source = _m2_cohort_source(specs)
    monkeypatch.setattr(m2_cohort_export, "DEFAULT_M2_TARDINESS_COHORTS", specs)
    monkeypatch.setattr(
        m2_cohort_export, "CoreIdentitySnapshotHttpSource", lambda **_: source
    )
    monkeypatch.setattr(
        m2_cohort_export, "simulator_identity_core_credentials", lambda: None
    )
    output = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "m2_cohort_export",
            "--profile",
            "m2-tardiness-cohort",
            "--cohort-count",
            "5",
            "--output-root",
            str(output),
        ],
    )

    assert m2_cohort_export.main() == 0

    stdout = json.loads(capsys.readouterr().out)
    manifest = json.loads((output / "cohort-manifest.json").read_text())
    assert stdout["cohort_count"] == 5
    assert {item["order_id"] for item in manifest["cohorts"]} == {
        spec.order_id for spec in specs
    }


def test_m2_tardiness_cohort_seed_enables_disjoint_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _InsertRepo(_Repo):
        def insert(self, entity: Entity) -> None:
            self.entities[(type(entity), entity.id)] = entity

    repo = _InsertRepo([])
    monkeypatch.delenv(TARDINESS_COHORT_SEED_ENV, raising=False)
    assert not ensure_m2_tardiness_cohort_seed_if_enabled(repo)
    assert not ensure_m2_tardiness_cohort_seed_if_enabled(repo, "0")
    assert not repo.entities
    assert ensure_m2_tardiness_cohort_seed_if_enabled(repo, "1")
    assert ensure_m2_tardiness_cohort_seed_if_enabled(repo, "1")

    report = m2_cohort_export.export_independent_m2_cohort_bundles(
        ONE_SEED,
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=_Source(repo),
        cohorts=DEFAULT_M2_TARDINESS_COHORTS,
        profile=m2_cohort_export.TARDINESS_COHORT_PROFILE,
    )
    assert report.cohort_count == 10
    assert report.lineage_group_count == 10
    assert not report.lineage_overlap_detected
