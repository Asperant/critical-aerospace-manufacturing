"""WP-SIM-007 opt-in multi-lot M2 tardiness producer seed tests.

The repository is an in-memory double behind the real Core identity snapshot
query. These tests show the seeded identities and the export; they do not run
against PostgreSQL.
"""

from __future__ import annotations

from typing import Any, TypeVar, cast

import pytest
from cap_demo_runtime.core_history_export import (
    export_core_bound_m2_tardiness_cohort,
)
from cap_demo_runtime.history_seed import (
    DEFAULT_INDEPENDENT_HISTORY_COHORTS,
    HISTORY_ALL_LOT_IDS,
    HISTORY_COMPONENT_IDS,
    HISTORY_LOT_ID,
    M2_EXTRA_LOTS_PER_ORDER,
    M2_TARDINESS_COHORT_SEED_ENV,
    HistoryIdentityConflict,
    IndependentHistoryCohortSpec,
    ensure_history_identity_seed,
    ensure_independent_history_cohort_seed,
    ensure_independent_history_cohort_seed_if_enabled,
    ensure_m2_tardiness_cohort_seed,
    ensure_m2_tardiness_cohort_seed_if_enabled,
    m2_extra_lot_ids,
    m2_tardiness_cohort_seed_enabled,
    m2_tardiness_extra_entities,
)
from cap_demo_runtime.m2_cohort_export import (
    COMPONENT_HISTORY_PROFILE,
    TARDINESS_COHORT_PROFILE,
    export_independent_m2_cohort_bundles,
)
from manufacturing_core.domain import (
    Entity,
    Lot,
    ManufacturingRoute,
    ProductionOrderWithFamily,
    SerializedComponent,
)
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_simulator.scenario_library import SeedSet

EntityModel = TypeVar("EntityModel", bound=Entity)

SEEDS = SeedSet("operational-development", "1.0.0", (7, 19))
SPECS = DEFAULT_INDEPENDENT_HISTORY_COHORTS
INDEPENDENT_ROWS = 70  # ten cohorts of seven rows, from the existing seed
M2_ROWS = len(SPECS) * M2_EXTRA_LOTS_PER_ORDER * 2  # one lot and one component each


class _Repo:
    def __init__(self) -> None:
        self.entities: dict[tuple[type[Entity], str], Entity] = {}
        self.inserts = 0

    def get(self, model: type[EntityModel], identity: str) -> EntityModel | None:
        return cast(EntityModel | None, self.entities.get((model, identity)))

    def insert(self, entity: Entity) -> None:
        self.entities[(type(entity), entity.id)] = entity
        self.inserts += 1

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


class _CoreSnapshotAdapter:
    def __init__(self, repo: _Repo) -> None:
        self._repo = repo

    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1:
        return query_simulator_identity_snapshot_v1(
            cast(CoreRepository, self._repo), request
        )


def _seeded() -> _Repo:
    repo = _Repo()
    assert ensure_m2_tardiness_cohort_seed_if_enabled(repo, "1")
    return repo


def _export(repo: _Repo, profile: str) -> Any:
    return export_independent_m2_cohort_bundles(
        SEEDS,
        world_id="DEMO-WORLD",
        branch_id="PRIMARY",
        source=_CoreSnapshotAdapter(repo),
        cohorts=SPECS,
        profile=profile,
    )


# ----------------------------------------------------------------- the flag


def test_seed_is_off_by_default_and_inserts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(M2_TARDINESS_COHORT_SEED_ENV, raising=False)
    repo = _Repo()

    assert not m2_tardiness_cohort_seed_enabled()
    assert not ensure_m2_tardiness_cohort_seed_if_enabled(repo)
    assert not ensure_m2_tardiness_cohort_seed_if_enabled(repo, "0")
    assert repo.inserts == 0


def test_flag_reads_the_environment_and_accepts_exactly_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(M2_TARDINESS_COHORT_SEED_ENV, "1")

    assert m2_tardiness_cohort_seed_enabled()
    assert m2_tardiness_cohort_seed_enabled("1")


@pytest.mark.parametrize("value", ["", "true", "yes", "2", "01", " 1"])
def test_ambiguous_flag_values_fail_closed_without_inserting(value: str) -> None:
    repo = _Repo()

    with pytest.raises(ValueError, match="must be exactly 0 or 1"):
        ensure_m2_tardiness_cohort_seed_if_enabled(repo, value)

    assert repo.inserts == 0


def test_the_existing_independent_flag_does_not_seed_the_extra_lots() -> None:
    repo = _Repo()

    assert ensure_independent_history_cohort_seed_if_enabled(repo, "1")

    assert repo.inserts == INDEPENDENT_ROWS
    assert not any(
        key[1] in HISTORY_ALL_LOT_IDS[1 + len(SPECS) :] for key in repo.entities
    )


# ------------------------------------------------------------ the seed rows


def test_enabled_seed_adds_two_lots_with_components_to_each_of_ten_orders() -> None:
    repo = _seeded()

    assert repo.inserts == INDEPENDENT_ROWS + M2_ROWS == 110
    assert len(SPECS) == 10
    for spec in SPECS:
        lots = repo.lots_for_order(spec.order_id)
        assert len(lots) >= 3
        assert {lot.id for lot in lots} == {spec.lot_id, *m2_extra_lot_ids(spec)}
        for lot in lots:
            assert repo.components_for_lot(lot.id), lot.id


def test_extra_lots_share_the_existing_route_and_equipment() -> None:
    repo = _seeded()

    for spec in SPECS:
        order = repo.get(ProductionOrderWithFamily, spec.order_id)
        assert order is not None and order.route_id == spec.route_id
        route = repo.get(ManufacturingRoute, spec.route_id)
        assert route is not None
        assert {visit.equipment_id for visit in route.visits} == {spec.equipment_id}
        for lot_id in m2_extra_lot_ids(spec):
            lot = repo.get(Lot, lot_id)
            assert lot is not None and lot.order_id == spec.order_id


def test_existing_identities_and_one_lot_fixture_are_preserved() -> None:
    repo = _Repo()
    ensure_history_identity_seed(repo)
    ensure_independent_history_cohort_seed(repo)
    before = dict(repo.entities)

    ensure_m2_tardiness_cohort_seed(repo)

    assert repo.inserts == 7 + INDEPENDENT_ROWS + M2_ROWS
    for key, entity in before.items():
        assert repo.entities[key] is entity
    assert repo.lots_for_order("SIM-HISTORY-ORDER-001")[0].id == HISTORY_LOT_ID
    assert {item.id for item in repo.components_for_lot(HISTORY_LOT_ID)} == set(
        HISTORY_COMPONENT_IDS
    )


def test_reseeding_is_idempotent() -> None:
    repo = _seeded()
    snapshot = dict(repo.entities)

    ensure_m2_tardiness_cohort_seed(repo)
    assert ensure_m2_tardiness_cohort_seed_if_enabled(repo, "1")

    assert repo.inserts == INDEPENDENT_ROWS + M2_ROWS
    assert repo.entities == snapshot


def test_all_lot_ids_exclude_every_seeded_m2_lot_from_the_demo_cut() -> None:
    seeded_lots = {
        entity.id for entity in m2_tardiness_extra_entities() if isinstance(entity, Lot)
    }

    assert len(HISTORY_ALL_LOT_IDS) == len(set(HISTORY_ALL_LOT_IDS)) == 31
    assert HISTORY_ALL_LOT_IDS[0] == HISTORY_LOT_ID
    assert HISTORY_ALL_LOT_IDS[: 1 + len(SPECS)] == (
        HISTORY_LOT_ID,
        *(spec.lot_id for spec in SPECS),
    )
    assert len(seeded_lots) == len(SPECS) * M2_EXTRA_LOTS_PER_ORDER
    assert seeded_lots <= set(HISTORY_ALL_LOT_IDS)


# ----------------------------------------------------------------- conflicts


def test_a_conflicting_extra_lot_fails_closed_without_a_partial_seed() -> None:
    repo = _Repo()
    ensure_independent_history_cohort_seed(repo)
    victim = m2_extra_lot_ids(SPECS[2])[0]
    repo.insert(Lot(id=victim, revision="someone-elses-r1", order_id=SPECS[2].order_id))
    inserts = repo.inserts

    with pytest.raises(HistoryIdentityConflict, match=victim):
        ensure_m2_tardiness_cohort_seed(repo)

    assert repo.inserts == inserts
    assert repo.get(Lot, victim) == Lot(
        id=victim, revision="someone-elses-r1", order_id=SPECS[2].order_id
    )
    assert repo.get(SerializedComponent, f"{victim}-COMP-01") is None


def test_an_extra_lot_owned_by_another_order_is_a_conflict() -> None:
    repo = _seeded()
    victim = m2_extra_lot_ids(SPECS[0])[1]
    original = cast(Lot, repo.get(Lot, victim))
    repo.entities[(Lot, victim)] = original.model_copy(
        update={"order_id": SPECS[1].order_id}
    )
    inserts = repo.inserts

    with pytest.raises(HistoryIdentityConflict, match=victim):
        ensure_m2_tardiness_cohort_seed(repo)

    assert repo.inserts == inserts


def test_drift_of_an_existing_cohort_lot_fails_closed() -> None:
    repo = _seeded()
    key = (Lot, SPECS[0].lot_id)
    repo.entities[key] = repo.entities[key].model_copy(update={"revision": "tampered"})

    with pytest.raises(HistoryIdentityConflict, match=SPECS[0].lot_id):
        ensure_m2_tardiness_cohort_seed(repo)


def test_duplicate_identities_are_rejected_before_any_insert() -> None:
    first, second = (
        IndependentHistoryCohortSpec(
            cohort_index=index,
            family_id=f"F{index}",
            equipment_id=f"E{index}",
            route_id=f"R{index}",
            visit_ids=(f"V{index}",),
            order_id=f"O{index}",
            lot_id=lot_id,
            component_ids=(f"C{index}",),
        )
        for index, lot_id in ((1, "A-LOT"), (2, "A-LOT-02"))
    )
    repo = _Repo()

    with pytest.raises(HistoryIdentityConflict, match="duplicate M2 cohort lot_id"):
        ensure_m2_tardiness_cohort_seed(repo, specs=(first, second))

    assert repo.inserts == 0


def test_an_extra_component_id_owned_by_another_cohort_is_rejected() -> None:
    first, second = (
        IndependentHistoryCohortSpec(
            cohort_index=index,
            family_id=f"F{index}",
            equipment_id=f"E{index}",
            route_id=f"R{index}",
            visit_ids=(f"V{index}",),
            order_id=f"O{index}",
            lot_id=f"L{index}",
            component_ids=components,
        )
        for index, components in ((1, ("C1",)), (2, ("L1-02-COMP-01",)))
    )

    assert m2_extra_lot_ids(first) == ("L1-02", "L1-03")
    with pytest.raises(HistoryIdentityConflict, match="duplicate M2 cohort component"):
        m2_tardiness_extra_entities((first, second))


# ------------------------------------------------------------------- export


def test_seeded_orders_export_bound_late_and_on_time_outcomes_from_completions() -> (
    None
):
    repo = _seeded()

    report = _export(repo, TARDINESS_COHORT_PROFILE)

    assert report.cohort_count == 10 and report.lineage_overlap_detected is False
    for item in report.cohorts:
        bundle = item.bundle
        assert bundle["core_binding_status"] == "BOUND"
        assert bundle["oracle_data_included"] is False
        assert bundle["scenario"]["scenario_id"] == "core-bound-m2-tardiness-cohort"
        expected_lots = {item.spec.lot_id, *m2_extra_lot_ids(item.spec)}
        assert len(expected_lots) >= 3
        for seed in SEEDS.seeds:
            due: dict[str, int] = {}
            completed: dict[str, int] = {}
            for record in bundle["records"]:
                if record["seed"] != seed:
                    continue
                attributes = record["event"]["attributes"]
                if record["event"]["kind"] == "LOT_RELEASED":
                    due[attributes["lot_id"]] = attributes["due_at"]
                elif record["event"]["kind"] == "LOT_COMPLETED":
                    completed[attributes["lot_id"]] = record["simulation_time"]["tick"]
            assert set(due) == set(completed) == expected_lots
            assert any(completed[lot] > due[lot] for lot in expected_lots)
            assert any(completed[lot] <= due[lot] for lot in expected_lots)


def test_seeded_m2_export_replays_identically() -> None:
    first = _export(_seeded(), TARDINESS_COHORT_PROFILE)
    second = _export(_seeded(), TARDINESS_COHORT_PROFILE)

    assert [dict(item.bundle) for item in first.cohorts] == [
        dict(item.bundle) for item in second.cohorts
    ]


def test_single_order_export_matches_the_direct_core_bound_path() -> None:
    repo = _seeded()
    spec = SPECS[0]

    bundle = export_core_bound_m2_tardiness_cohort(
        SEEDS,
        core_order_id=spec.order_id,
        world_id="DEMO-WORLD",
        branch_id="PRIMARY",
        source=_CoreSnapshotAdapter(repo),
    )

    assert bundle["core_binding_status"] == "BOUND"
    assert {
        record["event"]["attributes"]["lot_id"]
        for record in bundle["records"]
        if record["event"]["kind"] == "LOT_COMPLETED"
    } == {spec.lot_id, *m2_extra_lot_ids(spec)}


def test_default_component_history_profile_is_unchanged_by_the_extra_lots() -> None:
    report = _export(_seeded(), COMPONENT_HISTORY_PROFILE)

    assert report.cohort_count == 10
    assert {item.bundle["scenario"]["scenario_id"] for item in report.cohorts} == {
        "core-bound-component-history"
    }
    for item in report.cohorts:
        assert all(
            "due_at" not in record["event"]["attributes"]
            for record in item.bundle["records"]
        )
