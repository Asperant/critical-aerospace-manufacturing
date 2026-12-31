"""WP-SIM-004 versioned world snapshot, restore, fork, and isolation tests (AV-SCEN-09/10)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from cap_artifacts import (
    ArtifactReference,
    ArtifactStore,
    Credentials,
    S3Client,
    StoreConfig,
)
from manufacturing_simulator import (
    WORLD_SNAPSHOT_SCHEMA,
    EventSpec,
    Kernel,
    ListPublisher,
    ScenarioEngine,
    WorldScopeMismatchError,
    WorldSnapshotError,
    WorldSnapshotV1,
    assert_world_scope,
    capture_world_snapshot,
    edd,
    fifo,
    fork_isolated_world,
    inject_scoped_event,
    make_payload,
    read_world_snapshot,
    read_world_snapshot_artifact,
    restore_world_snapshot,
    write_world_snapshot,
    write_world_snapshot_artifact,
)
from manufacturing_simulator.operations import (
    EquipmentSpec,
    FacilityConfig,
    HoldSpec,
    LotSpec,
    OperationalFacility,
    RouteSpec,
    VisitSpec,
    scenario_config,
)


def _sample_facility_config(*, world_id: str = "WORLD-PRIMARY") -> FacilityConfig:
    return FacilityConfig(
        world_id=world_id,
        equipment=(
            EquipmentSpec(
                equipment_id="EQ-1",
                operation_classes=("MILL",),
                mtbf=200,
                mttr=15,
                degrade_after=20,
                critical_after=60,
            ),
            EquipmentSpec(
                equipment_id="EQ-2",
                operation_classes=("MILL",),
                mtbf=300,
                mttr=10,
            ),
        ),
        routes=(
            RouteSpec(
                route_id="ROUTE-1",
                revision="route-r1",
                visits=(
                    VisitSpec(
                        visit_id="V1",
                        operation_class="MILL",
                        eligible_equipment=("EQ-1", "EQ-2"),
                        mean_duration=25,
                        inspect=True,
                        defect_per_mille=100,
                    ),
                    VisitSpec(
                        visit_id="V2",
                        operation_class="MILL",
                        eligible_equipment=("EQ-1", "EQ-2"),
                        mean_duration=30,
                    ),
                ),
            ),
        ),
        lots=(
            LotSpec(
                lot_id="LOT-A",
                order_id="ORD-1",
                route_id="ROUTE-1",
                release_at=0,
                due_at=80,
            ),
            LotSpec(
                lot_id="LOT-B",
                order_id="ORD-1",
                route_id="ROUTE-1",
                release_at=5,
                due_at=90,
            ),
            LotSpec(
                lot_id="LOT-C",
                order_id="ORD-1",
                route_id="ROUTE-1",
                release_at=10,
                due_at=70,
            ),
        ),
        holds=(HoldSpec(lot_id="LOT-B", placed_at=12, released_at=22),),
    )


def _build_world(
    cfg: FacilityConfig, *, seed: int = 42, horizon: int = 500, policy=None
):
    publisher = ListPublisher()
    facility = OperationalFacility(
        cfg,
        provider=fifo() if policy is None else policy,
        publisher=publisher,
    )
    sc = scenario_config(cfg, seed=seed, horizon=horizon, scenario_id="wp-sim-004-test")
    handlers = facility.handlers()
    world = ScenarioEngine(handlers).initialize(sc)
    kernel = Kernel(world, handlers)
    return kernel, facility, publisher


def test_mid_run_snapshot_and_restore_matches_uninterrupted_primary_run() -> None:
    cfg = _sample_facility_config()
    primary_k, primary_f, _ = _build_world(cfg, seed=101, horizon=600)
    # Run first 8 events
    primary_k.run(600, 8)
    snapshot = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-MID-8",
        kernel=primary_k,
        facility=primary_f,
        facility_config=cfg,
    )
    assert snapshot.schema_version == WORLD_SNAPSHOT_SCHEMA
    assert snapshot.content_digest.startswith("sha256:")

    # Finish primary uninterrupted
    primary_k.run(600, 500)
    restored = restore_world_snapshot(snapshot, provider=fifo())
    restored.kernel.run(600, 500)

    assert restored.kernel.world.clock.now == primary_k.world.clock.now
    assert restored.facility.lot_reports() == primary_f.lot_reports()
    assert restored.facility.equipment_reports() == primary_f.equipment_reports()
    assert restored.kernel.records() == primary_k.records()


def test_fork_isolation_never_mutates_parent_snapshot_or_primary_world() -> None:
    cfg = _sample_facility_config()
    primary_k, primary_f, _ = _build_world(cfg, seed=77, horizon=600)
    primary_k.run(600, 6)
    snapshot = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-FORK-BASE",
        kernel=primary_k,
        facility=primary_f,
        facility_config=cfg,
    )
    before_digest = snapshot.content_digest
    before_primary_reports = primary_f.lot_reports()
    before_primary_now = primary_k.world.clock.now

    # Fork with a different dispatch rule and inject an equipment failure into the fork
    fork = fork_isolated_world(
        snapshot,
        fork_world_id="WORLD-WHATIF-1",
        common_random_numbers=True,
        provider=edd(),
        extra_events=(
            EventSpec(
                time=primary_k.world.clock.now + 1,
                kind="equipment.fail",
                payload=make_payload(
                    {"equipment": "EQ-1", "gen": -1, "world_id": "WORLD-WHATIF-1"}
                ),
                event_id="fork-fail-1",
            ),
        ),
    )
    fork.kernel.run(600, 500)

    assert fork.world_id == "WORLD-WHATIF-1"
    assert fork.facility_config.world_id == "WORLD-WHATIF-1"
    # Parent snapshot and primary world state remain completely untouched
    assert snapshot.content_digest == before_digest
    assert primary_f.lot_reports() == before_primary_reports
    assert primary_k.world.clock.now == before_primary_now


def test_world_scope_guards_reject_same_world_fork_and_cross_world_injection() -> None:
    cfg = _sample_facility_config()
    k, f, _ = _build_world(cfg, seed=19, horizon=400)
    snap = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-GUARD",
        kernel=k,
        facility=f,
        facility_config=cfg,
    )

    with pytest.raises(WorldScopeMismatchError):
        fork_isolated_world(snap, fork_world_id="WORLD-PRIMARY")
    with pytest.raises(WorldScopeMismatchError):
        fork_isolated_world(snap, fork_world_id="   ")
    with pytest.raises(WorldScopeMismatchError):
        restore_world_snapshot(snap, expected_world_id="WORLD-OTHER")
    with pytest.raises(WorldScopeMismatchError):
        assert_world_scope("WORLD-A", "WORLD-B", action="command")

    fork = fork_isolated_world(snap, fork_world_id="WORLD-CHILD", provider=fifo())
    with pytest.raises(WorldScopeMismatchError):
        inject_scoped_event(
            fork,
            EventSpec(
                time=0, kind="hold.place", payload=make_payload({"lot": "LOT-A"})
            ),
            target_world_id="WORLD-PRIMARY",
        )
    with pytest.raises(WorldScopeMismatchError):
        inject_scoped_event(
            fork,
            EventSpec(
                time=0,
                kind="hold.place",
                payload=make_payload({"lot": "LOT-A", "world_id": "WORLD-PRIMARY"}),
            ),
            target_world_id="WORLD-CHILD",
        )


def test_snapshot_artifact_persistence_tamper_and_oracle_rejection(
    tmp_path: Path,
) -> None:
    cfg = _sample_facility_config()
    k, f, _ = _build_world(cfg, seed=31, horizon=400)
    k.run(400, 5)
    snap = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-FILE-1",
        kernel=k,
        facility=f,
        facility_config=cfg,
    )
    out_file = write_world_snapshot(snap, tmp_path / "snap.v1.json")
    loaded = read_world_snapshot(out_file)
    assert loaded.content_digest == snap.content_digest

    # Tampered digest or clock fails closed
    tampered = json.loads(out_file.read_text(encoding="utf-8"))
    tampered["clock_now"] = int(tampered["clock_now"]) + 99
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(WorldSnapshotError, match="content_digest mismatch"):
        read_world_snapshot(tampered_path)

    # Oracle/ground-truth field in snapshot or fork event fails closed
    oracle_doc = json.loads(out_file.read_text(encoding="utf-8"))
    oracle_doc["world_state"]["ground_truth_label"] = "DEFECT"
    with pytest.raises(WorldSnapshotError, match="Oracle/evaluator field"):
        WorldSnapshotV1.from_document(oracle_doc)
    with pytest.raises(WorldSnapshotError, match="Oracle/evaluator field"):
        fork_isolated_world(
            snap,
            fork_world_id="WORLD-FORK-ORACLE",
            extra_events=(
                EventSpec(
                    time=k.world.clock.now,
                    kind="hold.place",
                    payload=make_payload({"lot": "LOT-A", "oracle_cause": "WEAR"}),
                ),
            ),
        )


def test_world_context_v1_creation_time_classification_and_fail_closed() -> None:
    from jsonschema import Draft202012Validator
    from manufacturing_simulator.world_context import (
        InMemoryWorldContextRegistry,
        SimulatorWorldKind,
        WorldContextConflictError,
        WorldContextError,
        WorldContextMismatchError,
        WorldContextNotFoundError,
        WorldContextRecord,
    )

    repo_root = Path(__file__).resolve().parents[3]
    req_schema = json.loads(
        (
            repo_root
            / "services/manufacturing-simulator/contracts/v1/world-context-request.v1.schema.json"
        ).read_text(encoding="utf-8")
    )
    res_schema = json.loads(
        (
            repo_root
            / "services/manufacturing-simulator/contracts/v1/world-context.v1.schema.json"
        ).read_text(encoding="utf-8")
    )
    fixture = json.loads(
        (
            repo_root
            / "services/manufacturing-simulator/contracts/v1/world-context.contract-test.json"
        ).read_text(encoding="utf-8")
    )
    req_val = Draft202012Validator(req_schema)
    res_val = Draft202012Validator(res_schema)
    res_val.validate(fixture)
    req_val.validate(
        {
            "world_id": fixture["world_id"],
            "simulation_run_id": fixture["simulation_run_id"],
            "branch_id": fixture["branch_id"],
        }
    )

    registry = InMemoryWorldContextRegistry()
    primary = WorldContextRecord(
        world_id="DEMO-WORLD",
        world_kind=SimulatorWorldKind.PRIMARY,
        simulation_run_id="sim-run-primary-1",
        branch_id="PRIMARY",
        parent_world_id=None,
    )
    assert registry.register_world(primary) == primary
    # Idempotent exact replay succeeds
    assert registry.register_world(primary) == primary

    # Conflicting re-registration fails closed
    with pytest.raises(WorldContextConflictError):
        registry.register_world(
            WorldContextRecord(
                world_id="DEMO-WORLD",
                world_kind=SimulatorWorldKind.WHAT_IF,
                simulation_run_id="sim-run-primary-1",
                branch_id="PRIMARY",
                parent_world_id=None,
            )
        )

    # Forking a child world requires non-PRIMARY kind and preserves parent_world_id
    what_if = registry.fork_world(
        parent_world_id="DEMO-WORLD",
        world_id="DEMO-WORLD-WHATIF-1",
        world_kind=SimulatorWorldKind.WHAT_IF,
        simulation_run_id="sim-run-whatif-1",
        branch_id="recovery-alt-cnc",
    )
    assert what_if.parent_world_id == "DEMO-WORLD"
    res_val.validate(what_if.to_v1_dict())

    with pytest.raises(WorldContextError, match="FORKED_WORLD_CANNOT_BE_PRIMARY"):
        registry.fork_world(
            parent_world_id="DEMO-WORLD",
            world_id="DEMO-WORLD-BAD-PRIMARY",
            world_kind=SimulatorWorldKind.PRIMARY,
            simulation_run_id="sim-run-bad-1",
            branch_id="PRIMARY",
        )

    # Exact query succeeds and matches contract schema
    out = registry.query_v1(
        {
            "world_id": "DEMO-WORLD",
            "simulation_run_id": "sim-run-primary-1",
            "branch_id": "PRIMARY",
        }
    )
    res_val.validate(out)
    assert out["world_kind"] == "PRIMARY"
    assert out["parent_world_id"] is None

    # Unknown world or mismatched run/branch fails closed
    with pytest.raises(WorldContextNotFoundError):
        registry.query_v1(
            {
                "world_id": "UNKNOWN-WORLD",
                "simulation_run_id": "sim-run-primary-1",
                "branch_id": "PRIMARY",
            }
        )
    with pytest.raises(WorldContextMismatchError):
        registry.query_v1(
            {
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "wrong-run",
                "branch_id": "PRIMARY",
            }
        )
    with pytest.raises(WorldContextMismatchError):
        registry.query_v1(
            {
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "sim-run-primary-1",
                "branch_id": "WHAT_IF",
            }
        )

    # Oracle field in query fails closed
    with pytest.raises(WorldContextError, match="ORACLE_FIELD_FORBIDDEN"):
        registry.query_v1(
            {
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "sim-run-primary-1",
                "branch_id": "PRIMARY",
                "oracle_label": "WEAR",
            }
        )


def test_snapshot_capture_fork_and_restore_bind_world_context_registry() -> None:
    from manufacturing_simulator.world_context import (
        InMemoryWorldContextRegistry,
        SimulatorWorldKind,
        WorldContextMismatchError,
    )

    fac_cfg = _sample_facility_config(world_id="DEMO-WORLD")
    k, fac, _ = _build_world(fac_cfg, seed=99)
    reg = InMemoryWorldContextRegistry()
    snap = capture_world_snapshot(
        world_id="DEMO-WORLD",
        snapshot_id="snap-wc-1",
        kernel=k,
        facility=fac,
        facility_config=fac_cfg,
        world_context_registry=reg,
        world_kind=SimulatorWorldKind.PRIMARY,
        simulation_run_id="sim-run-1",
        branch_id="PRIMARY",
    )
    assert (
        reg.query_v1(
            {
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "sim-run-1",
                "branch_id": "PRIMARY",
            }
        )["world_kind"]
        == "PRIMARY"
    )

    # Restore verifies run/branch against registry and fails closed on mismatch
    restored = restore_world_snapshot(
        snap,
        world_context_registry=reg,
        simulation_run_id="sim-run-1",
        branch_id="PRIMARY",
    )
    assert restored.world_id == "DEMO-WORLD"
    with pytest.raises(WorldContextMismatchError):
        restore_world_snapshot(
            snap,
            world_context_registry=reg,
            simulation_run_id="sim-run-1",
            branch_id="WRONG-BRANCH",
        )

    # Fork registers WHAT_IF child world with parent_world_id
    forked = fork_isolated_world(
        snap,
        fork_world_id="DEMO-WORLD-FORK-1",
        world_context_registry=reg,
        world_kind=SimulatorWorldKind.WHAT_IF,
        simulation_run_id="sim-run-fork-1",
        branch_id="alt-cnc",
    )
    assert forked.world_id == "DEMO-WORLD-FORK-1"
    fork_doc = reg.query_v1(
        {
            "world_id": "DEMO-WORLD-FORK-1",
            "simulation_run_id": "sim-run-fork-1",
            "branch_id": "alt-cnc",
        }
    )
    assert fork_doc["world_kind"] == "WHAT_IF"
    assert fork_doc["parent_world_id"] == "DEMO-WORLD"


class _MemoryS3:
    """In-memory S3 transport for the real ArtifactStore; not a SeaweedFS test."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.requests = 0
        self.unavailable = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.unavailable:
            return httpx.Response(503)
        path = request.url.path.lstrip("/")
        if "list-type" in request.url.params:
            prefix = f"{path}/{request.url.params['prefix']}"
            keys = "".join(
                f"<Contents><Key>{key}</Key></Contents>"
                for key in self.objects
                if key.startswith(prefix)
            )
            return httpx.Response(
                200, content=f"<ListBucketResult>{keys}</ListBucketResult>".encode()
            )
        if request.method == "PUT":
            self.objects[path] = request.content
            return httpx.Response(200)
        if path not in self.objects:
            return httpx.Response(404)
        return httpx.Response(200, content=self.objects[path])


def _artifact_store() -> tuple[ArtifactStore, _MemoryS3]:
    s3 = _MemoryS3()
    config = StoreConfig("http://s3.test:8333", Credentials("cap-test", "unused"))
    return ArtifactStore(S3Client(config, transport=httpx.MockTransport(s3))), s3


def _mid_run_snapshot() -> tuple[Kernel, OperationalFacility, WorldSnapshotV1]:
    cfg = _sample_facility_config()
    kernel, facility, _ = _build_world(cfg, seed=53, horizon=600)
    kernel.run(600, 8)
    snapshot = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-OBJ-1",
        kernel=kernel,
        facility=facility,
        facility_config=cfg,
    )
    return kernel, facility, snapshot


def _put(store: ArtifactStore, data: bytes, **overrides: Any) -> ArtifactReference:
    fields: dict[str, Any] = {
        "artifact_type": "simulation_snapshot",
        "artifact_class": "SNAPSHOT_CHECKPOINT",
        "format_version": WORLD_SNAPSHOT_SCHEMA,
        "content_type": "application/json",
        "retention_class": "RC-B",
        "logical_owner": "manufacturing-simulator",
        "producer": {"service": "manufacturing-simulator", "version": "0.1.0"},
        "classification": "SENSITIVE",
        "context": {
            "world_id": "WORLD-PRIMARY",
            "simulation_run_id": None,
            "branch_id": None,
        },
    }
    fields.update(overrides)
    return store.store(data, **fields)


def test_snapshot_artifact_reference_roundtrip_restores_the_same_run() -> None:
    primary_k, primary_f, snapshot = _mid_run_snapshot()
    store, s3 = _artifact_store()

    ref = write_world_snapshot_artifact(
        snapshot, store, simulation_run_id="sim-run-1", branch_id="PRIMARY"
    )

    (stored,) = s3.objects.values()
    assert ref.lifecycle_status == "AVAILABLE"
    assert ref.data["artifact_type"] == "simulation_snapshot"
    assert ref.data["artifact_class"] == "SNAPSHOT_CHECKPOINT"
    assert ref.data["classification"] == "SENSITIVE"
    assert ref.data["context"] == {
        "world_id": "WORLD-PRIMARY",
        "simulation_run_id": "sim-run-1",
        "branch_id": "PRIMARY",
    }
    assert ref.digest.value == hashlib.sha256(stored).hexdigest()
    assert ref.digest.size_bytes == len(stored)

    loaded = read_world_snapshot_artifact(ref, store, expected_world_id="WORLD-PRIMARY")
    assert loaded.content_digest == snapshot.content_digest
    primary_k.run(600, 500)
    restored = restore_world_snapshot(loaded, provider=fifo())
    restored.kernel.run(600, 500)
    assert restored.kernel.records() == primary_k.records()
    assert restored.facility.lot_reports() == primary_f.lot_reports()


@pytest.mark.parametrize(
    "overrides",
    [
        {"artifact_type": "inspection_image"},
        {"artifact_class": "OPERATIONAL_EVIDENCE"},
        {"format_version": "simulator.world-snapshot.v2"},
        {"content_type": "application/octet-stream"},
    ],
)
def test_snapshot_artifact_with_wrong_metadata_is_not_read(
    overrides: dict[str, str],
) -> None:
    store, s3 = _artifact_store()
    ref = _put(store, b"{}", **overrides)
    before = s3.requests
    with pytest.raises(WorldSnapshotError, match=f"{next(iter(overrides))} must be"):
        read_world_snapshot_artifact(ref, store)
    assert s3.requests == before


def test_snapshot_artifact_unusable_reference_is_not_read() -> None:
    _, _, snapshot = _mid_run_snapshot()
    store, s3 = _artifact_store()
    ref = write_world_snapshot_artifact(snapshot, store)
    before = s3.requests
    for bad in (
        ref.with_status("QUARANTINED"),
        ArtifactReference({**ref.to_dict(), "context": None}),
        ArtifactReference({"artifact_id": ref.artifact_id}),
        ref.to_dict(),
    ):
        with pytest.raises(WorldSnapshotError):
            read_world_snapshot_artifact(bad, store)  # type: ignore[arg-type]
    assert s3.requests == before


def test_snapshot_artifact_world_context_must_match() -> None:
    _, _, snapshot = _mid_run_snapshot()
    store, _ = _artifact_store()
    ref = write_world_snapshot_artifact(snapshot, store)
    with pytest.raises(WorldScopeMismatchError):
        read_world_snapshot_artifact(ref, store, expected_world_id="WORLD-OTHER")

    raw = json.dumps(snapshot.to_document()).encode()
    for world_id in (None, "WORLD-OTHER"):
        context = {"world_id": world_id, "simulation_run_id": None, "branch_id": None}
        with pytest.raises(WorldScopeMismatchError):
            read_world_snapshot_artifact(_put(store, raw, context=context), store)


def _edited(edit: Callable[[dict[str, Any]], None]) -> Callable[[bytes], bytes]:
    def apply(raw: bytes) -> bytes:
        document = json.loads(raw)
        edit(document)
        return json.dumps(document).encode()

    return apply


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda raw: b"not json", "malformed"),
        (lambda raw: b"\xff\xfe\x00", "malformed"),
        (lambda raw: b"[]", "must be a mapping"),
        (
            _edited(lambda d: d.update(schema_version="simulator.world-snapshot.v2")),
            "unsupported snapshot schema",
        ),
        (_edited(lambda d: d.update(clock_now=d["clock_now"] + 1)), "digest mismatch"),
        (_edited(lambda d: d.update(clock_now=float("inf"))), "malformed"),
        (_edited(lambda d: d.update(rng_streams=[])), "malformed"),
        (
            _edited(lambda d: d["world_state"].update(ground_truth_label="DEFECT")),
            "Oracle/evaluator field",
        ),
    ],
)
def test_snapshot_artifact_invalid_content_fails_closed(
    mutate: Callable[[bytes], bytes], message: str
) -> None:
    _, _, snapshot = _mid_run_snapshot()
    store, _ = _artifact_store()
    ref = _put(store, mutate(json.dumps(snapshot.to_document()).encode()))
    with pytest.raises(WorldSnapshotError, match=message):
        read_world_snapshot_artifact(ref, store)


def test_snapshot_artifact_storage_failures_fail_closed() -> None:
    _, _, snapshot = _mid_run_snapshot()
    store, s3 = _artifact_store()
    ref = write_world_snapshot_artifact(snapshot, store)
    ((key, data),) = s3.objects.items()

    s3.objects[key] = data[:-1] + b" "
    with pytest.raises(WorldSnapshotError, match="checksum mismatch"):
        read_world_snapshot_artifact(ref, store)
    del s3.objects[key]
    with pytest.raises(WorldSnapshotError, match="no bytes"):
        read_world_snapshot_artifact(ref, store)

    s3.unavailable = True
    with pytest.raises(WorldSnapshotError, match="HTTP 503"):
        read_world_snapshot_artifact(ref, store)
    with pytest.raises(WorldSnapshotError, match="not stored"):
        write_world_snapshot_artifact(snapshot, store)


def test_snapshot_artifact_writer_uploads_nothing_for_invalid_input() -> None:
    _, _, snapshot = _mid_run_snapshot()
    store, s3 = _artifact_store()
    with pytest.raises(WorldSnapshotError, match="digest mismatch"):
        write_world_snapshot_artifact(
            replace(snapshot, clock_now=snapshot.clock_now + 1), store
        )
    with pytest.raises(WorldSnapshotError, match="not stored"):
        write_world_snapshot_artifact(snapshot, store, branch_id="not a branch id")
    assert s3.requests == 0
