"""WP-SIM-007 / WP-ML-003 independent canonical M2 cohort seed & export tests."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar, cast

import pytest
from ai_intelligence.predictive.history_v3 import (
    load_history_v3_export,
    m2_binding_gaps,
)
from cap_demo_runtime.history_seed import (
    DEFAULT_INDEPENDENT_HISTORY_COHORTS,
    INDEPENDENT_HISTORY_COHORT_SEED_ENV,
    HistoryIdentityConflict,
    IndependentHistoryCohortSpec,
    ensure_independent_history_cohort_seed,
    ensure_independent_history_cohort_seed_if_enabled,
    independent_history_cohort_seed_enabled,
)
from cap_demo_runtime.m2_cohort_export import (
    CohortLineageOverlapError,
    export_independent_m2_cohort_bundles,
    verify_disjoint_cohort_exports,
    write_independent_cohort_bundles,
)
from manufacturing_core.domain import Entity, Lot, SerializedComponent
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_simulator.scenario_library import SeedSet

EntityModel = TypeVar("EntityModel", bound=Entity)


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
            cast(Lot, item)
            for (entity_type, _), item in self.entities.items()
            if entity_type is Lot and cast(Lot, item).order_id == order_id
        )

    def components_for_lot(self, lot_id: str) -> tuple[SerializedComponent, ...]:
        return tuple(
            cast(SerializedComponent, item)
            for (entity_type, _), item in self.entities.items()
            if entity_type is SerializedComponent
            and cast(SerializedComponent, item).lot_id == lot_id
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


def test_independent_cohort_seed_inserts_10_disjoint_closures_and_respects_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo()
    monkeypatch.delenv(INDEPENDENT_HISTORY_COHORT_SEED_ENV, raising=False)
    assert not independent_history_cohort_seed_enabled()
    assert not ensure_independent_history_cohort_seed_if_enabled(repo, "0")
    assert repo.inserts == 0

    assert ensure_independent_history_cohort_seed_if_enabled(repo, "1")
    assert repo.inserts == 70
    # Re-run is idempotent
    ensure_independent_history_cohort_seed(repo)
    assert repo.inserts == 70

    # Drift fails closed
    key = next(k for k in repo.entities if k[1] == "SIM-HISTORY-COHORT-01-LOT")
    drifted = repo.entities[key].model_copy(update={"revision": "tampered"})
    repo.entities[key] = drifted
    with pytest.raises(HistoryIdentityConflict, match="SIM-HISTORY-COHORT-01-LOT"):
        ensure_independent_history_cohort_seed(repo)


def test_independent_m2_cohort_export_produces_disjoint_bound_bundles_without_overlap(
    tmp_path: Path,
) -> None:
    repo = _Repo()
    ensure_independent_history_cohort_seed(repo)
    source = _CoreSnapshotAdapter(repo)
    seed_set = SeedSet("operational-development", "1.0.0", (7, 19))

    report = export_independent_m2_cohort_bundles(
        seed_set,
        world_id="DEMO-WORLD",
        branch_id="PRIMARY",
        source=source,
        cohorts=DEFAULT_INDEPENDENT_HISTORY_COHORTS,
    )
    assert report.cohort_count == 10
    assert report.lineage_group_count == 10
    assert report.lineage_overlap_detected is False

    summary_path = write_independent_cohort_bundles(report, tmp_path / "out")
    assert summary_path.is_file()
    for cohort in report.cohorts:
        loaded = load_history_v3_export(tmp_path / "out" / cohort.spec.slug)
        assert m2_binding_gaps(loaded) == ()

    # Writing to an existing path fails closed (immutable no-overwrite)
    with pytest.raises(FileExistsError):
        write_independent_cohort_bundles(report, tmp_path / "out")


def test_verify_disjoint_cohort_exports_rejects_overlapping_lots_or_components() -> (
    None
):
    repo = _Repo()
    ensure_independent_history_cohort_seed(repo)
    source = _CoreSnapshotAdapter(repo)
    seed_set = SeedSet("operational-development", "1.0.0", (7,))
    report = export_independent_m2_cohort_bundles(
        seed_set,
        world_id="DEMO-WORLD",
        branch_id="PRIMARY",
        source=source,
        cohorts=DEFAULT_INDEPENDENT_HISTORY_COHORTS[:5],
    )
    pairs = [(item.spec, dict(item.bundle)) for item in report.cohorts]
    # Forge overlapping lot ID in final cohort bundle
    last_spec, last_bundle = pairs[-1]
    first_spec = pairs[0][0]
    assert isinstance(first_spec, IndependentHistoryCohortSpec)
    bad_records = []
    for rec in last_bundle["records"]:
        rec_copy = dict(rec)
        refs = dict(rec_copy["canonical_references"])
        if refs.get("lot") is not None:
            refs["lot"] = {"id": first_spec.lot_id, "revision": "lot-r1"}
        rec_copy["canonical_references"] = refs
        bad_records.append(rec_copy)
    last_bundle["records"] = bad_records

    with pytest.raises(CohortLineageOverlapError, match="canonical lineage overlap"):
        verify_disjoint_cohort_exports(
            pairs,
            expected_world_id="DEMO-WORLD",
            expected_branch_id="PRIMARY",
            seed_set=seed_set,
            minimum_cohorts=5,
        )
