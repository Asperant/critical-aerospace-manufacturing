"""WP-SIM-007 M2 tardiness cohort producer over a real Core PostgreSQL database.

The opt-in multi-lot seed is applied through the real ``CoreRepository`` to the
disposable database created by ``outbox_twin_dsn``. The identity snapshot is read
back from that database with the real Core query, and the real Simulator exports
the ``m2-tardiness-cohort`` profile. Outcomes are derived only from the exported
``LOT_RELEASED.due_at`` scenario inputs and the actual ``LOT_COMPLETED`` ticks.

This proves the producer against PostgreSQL-backed Core identities and Simulator
output. It is synthetic and is not a WP-ML-006 consumer or evaluation result.
"""

# pyright: reportMissingImports=false, reportMissingTypeStubs=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import pytest
from cap_demo_runtime.history_seed import (
    DEFAULT_INDEPENDENT_HISTORY_COHORTS,
    M2_EXTRA_LOTS_PER_ORDER,
    ensure_m2_tardiness_cohort_seed_if_enabled,
    m2_extra_lot_ids,
)
from cap_demo_runtime.m2_cohort_export import (
    TARDINESS_COHORT_PROFILE,
    IndependentCohortExportReport,
    export_independent_m2_cohort_bundles,
)
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_simulator.scenario_library import SEED_SET_REGISTRY
from test_core_outbox_twin import (
    OutboxTwinDatabase,
    connect_dict,
    outbox_twin_dsn,  # noqa: F401 - imported fixture is re-exported to this module
)

pytestmark = pytest.mark.integration

SEED_SET = SEED_SET_REGISTRY.get("operational-development", "1.0.0")
SPECS = DEFAULT_INDEPENDENT_HISTORY_COHORTS
WORLD_ID = "DEMO-WORLD"
BRANCH_ID = "PRIMARY"
LOTS_PER_ORDER = 1 + M2_EXTRA_LOTS_PER_ORDER
# The existing cohort lot keeps its own components; each extra lot adds one.
COMPONENTS_PER_ORDER = {
    spec.order_id: len(spec.component_ids) + M2_EXTRA_LOTS_PER_ORDER for spec in SPECS
}
TOTAL_COMPONENTS = sum(COMPONENTS_PER_ORDER.values())


class _PostgresSnapshotSource:
    """Query the real Core snapshot, one read-only transaction per request."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self.requests = 0

    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1:
        self.requests += 1
        with connect_dict(self._dsn) as connection:
            return query_simulator_identity_snapshot_v1(
                CoreRepository(connection), request
            )


@pytest.fixture(scope="module")
def seeded_core(request: pytest.FixtureRequest) -> OutboxTwinDatabase:
    """Apply the opt-in M2 seed to the disposable Core database, nowhere else."""
    database = cast(
        OutboxTwinDatabase, request.getfixturevalue(outbox_twin_dsn.__name__)
    )
    _apply_seed(database)
    return database


def _apply_seed(database: OutboxTwinDatabase) -> None:
    with (
        connect_dict(database.core_runtime_dsn) as connection,
        connection.transaction(),
    ):
        assert ensure_m2_tardiness_cohort_seed_if_enabled(
            CoreRepository(connection), "1"
        )


def _export(database: OutboxTwinDatabase) -> IndependentCohortExportReport:
    return export_independent_m2_cohort_bundles(
        SEED_SET,
        world_id=WORLD_ID,
        branch_id=BRANCH_ID,
        source=_PostgresSnapshotSource(database.core_runtime_dsn),
        cohorts=SPECS,
        profile=TARDINESS_COHORT_PROFILE,
    )


def _oracle_keys(value: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            where = f"{path}/{key}"
            if "oracle" in str(key).lower() and key != "oracle_data_included":
                found.append(where)
            found.extend(_oracle_keys(item, where))
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            found.extend(_oracle_keys(item, f"{path}[{index}]"))
    return found


def _outcomes(bundle: Mapping[str, Any], seed: int) -> tuple[dict[str, int], ...]:
    """Return (due_at by lot, completion tick by lot) for one seed from events."""
    due: dict[str, int] = {}
    completed: dict[str, int] = {}
    for record in bundle["records"]:
        if record["seed"] != seed:
            continue
        event = record["event"]
        attributes = event["attributes"]
        if event["kind"] == "LOT_RELEASED":
            due[attributes["lot_id"]] = attributes["due_at"]
        elif event["kind"] == "LOT_COMPLETED":
            completed[attributes["lot_id"]] = record["simulation_time"]["tick"]
    return due, completed


def test_real_core_holds_ten_orders_with_three_lots_that_all_have_components(
    seeded_core: OutboxTwinDatabase,
) -> None:
    source = _PostgresSnapshotSource(seeded_core.core_runtime_dsn)
    for spec in SPECS:
        snapshot = source.query(
            SimulatorIdentitySnapshotRequestV1(
                contract_version="core.simulator-identity-snapshot.v1",
                world_id=WORLD_ID,
                simulation_run_id=f"SIM-RUN-M2-PROOF-{spec.cohort_index:02d}",
                branch_id=BRANCH_ID,
                order_id=spec.order_id,
            )
        )

        assert {lot.id for lot in snapshot.lots} == {
            spec.lot_id,
            *m2_extra_lot_ids(spec),
        }
        assert len(snapshot.lots) == LOTS_PER_ORDER
        assert all(lot.order_id == spec.order_id for lot in snapshot.lots)
        # Every lot carries at least one serialized component; none is shared.
        assert {item.lot_id for item in snapshot.components} == {
            lot.id for lot in snapshot.lots
        }
        assert len(snapshot.components) == COMPONENTS_PER_ORDER[spec.order_id]
        assert len({item.id for item in snapshot.components}) == len(
            snapshot.components
        )
        assert {item.id for item in snapshot.equipment} == {
            visit.equipment_id for visit in snapshot.route.visits
        }

    with connect_dict(seeded_core.core_runtime_dsn) as connection:
        orders = [spec.order_id for spec in SPECS]
        lots = connection.execute(
            "SELECT count(*) AS n FROM core.lot WHERE order_id = ANY(%s)", (orders,)
        ).fetchone()
        components = connection.execute(
            "SELECT count(*) AS n FROM core.serialized_component c "
            "JOIN core.lot l ON l.id = c.lot_id WHERE l.order_id = ANY(%s)",
            (orders,),
        ).fetchone()
    assert lots is not None and components is not None
    assert lots["n"] == len(SPECS) * LOTS_PER_ORDER
    assert components["n"] == TOTAL_COMPONENTS


def test_reapplying_the_seed_leaves_the_real_database_unchanged(
    seeded_core: OutboxTwinDatabase,
) -> None:
    def counts() -> tuple[int, int, int]:
        with connect_dict(seeded_core.core_runtime_dsn) as connection:
            row = connection.execute(
                "SELECT (SELECT count(*) FROM core.lot) AS lots, "
                "(SELECT count(*) FROM core.serialized_component) AS components, "
                "(SELECT count(*) FROM core.production_order) AS orders"
            ).fetchone()
        assert row is not None
        return row["lots"], row["components"], row["orders"]

    before = counts()
    _apply_seed(seeded_core)

    assert counts() == before


def test_export_is_bound_synthetic_without_oracle_inputs(
    seeded_core: OutboxTwinDatabase,
) -> None:
    report = _export(seeded_core)

    assert report.cohort_count == len(SPECS)
    assert report.lineage_overlap_detected is False
    assert report.seed_set_id == SEED_SET.seed_set_id
    for item in report.cohorts:
        bundle = item.bundle
        assert bundle["core_binding_status"] == "BOUND"
        assert bundle["provenance_class"] == "SYNTHETIC"
        assert bundle["oracle_data_included"] is False
        assert _oracle_keys(bundle) == []
        assert bundle["scenario"]["scenario_id"] == "core-bound-m2-tardiness-cohort"
        assert len(item.lot_ids) == LOTS_PER_ORDER
        assert len(item.component_ids) == COMPONENTS_PER_ORDER[item.spec.order_id]
        assert all(run["canonical_binding_status"] == "BOUND" for run in bundle["runs"])


def test_every_seed_has_real_late_and_on_time_completions(
    seeded_core: OutboxTwinDatabase,
) -> None:
    report = _export(seeded_core)

    for item in report.cohorts:
        expected_lots = {item.spec.lot_id, *m2_extra_lot_ids(item.spec)}
        for seed in SEED_SET.seeds:
            due, completed = _outcomes(item.bundle, seed)

            assert set(due) == set(completed) == expected_lots
            late = {lot for lot in expected_lots if completed[lot] > due[lot]}
            on_time = {lot for lot in expected_lots if completed[lot] <= due[lot]}
            assert late and on_time
            assert late | on_time == expected_lots


def test_cohorts_are_disjoint_in_real_core_identities(
    seeded_core: OutboxTwinDatabase,
) -> None:
    report = _export(seeded_core)

    lots = [lot for item in report.cohorts for lot in item.lot_ids]
    components = [part for item in report.cohorts for part in item.component_ids]
    runs = [run for item in report.cohorts for run in item.simulation_run_ids]
    digests = {
        (item.manifest_sha256, item.event_history_sha256) for item in report.cohorts
    }
    assert len(lots) == len(set(lots)) == len(SPECS) * LOTS_PER_ORDER
    assert len(components) == len(set(components)) == TOTAL_COMPONENTS
    assert len(runs) == len(set(runs))
    assert len(digests) == len(SPECS)
    assert report.lineage_group_count == len(SPECS)


def test_replay_against_the_same_real_database_is_identical(
    seeded_core: OutboxTwinDatabase,
) -> None:
    first = _export(seeded_core)
    second = _export(seeded_core)

    assert [dict(item.bundle) for item in first.cohorts] == [
        dict(item.bundle) for item in second.cohorts
    ]
    assert first.to_manifest_dict() == second.to_manifest_dict()
