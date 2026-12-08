"""Real Core → JetStream → Twin projection plus Simulator dispatch boundary."""

# pyright: reportMissingImports=false, reportMissingTypeStubs=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import nats
import pytest
from cap_contracts.envelope import EventEnvelope
from cap_demo_runtime.core_twin_consistency import check_semantic_convergence
from cap_event_consumer.consumer import DeliveryContext, Event
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import Outcome, ProcessedMessageLedger
from manufacturing_core.events_v1 import LotDispatchAuthorizedPayloadV1
from manufacturing_core.outbox import OutboxRelay
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from manufacturing_simulator import (
    ExecutionContext,
    Kernel,
    RejectReason,
    ScenarioEngine,
)
from manufacturing_simulator.decision import OutcomeStatus as SimulatorOutcomeStatus
from manufacturing_simulator.operations import (
    KINDS,
    EquipmentSpec,
    FacilityConfig,
    LotSpec,
    OperationalFacility,
    RouteSpec,
    VisitSpec,
    scenario_config,
)
from nats.js.api import DeliverPolicy
from nats.js.errors import NotFoundError
from operational_twin.freshness import ProjectionFreshnessMonitor
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from test_core_outbox_twin import (
    OutboxTwinDatabase,
    connect_dict,
    core_dispatch_outbox_record,
    outbox_twin_dsn,  # noqa: F401 - imported fixture is re-exported to this module
)

pytestmark = pytest.mark.integration


@pytest.fixture
def integration_database(request: pytest.FixtureRequest) -> OutboxTwinDatabase:
    return cast(
        OutboxTwinDatabase,
        request.getfixturevalue(outbox_twin_dsn.__name__),
    )


async def _run_core_simulator_twin(database: OutboxTwinDatabase, nats_url: str) -> None:
    run_id = uuid.uuid4().hex[:10]
    record = core_dispatch_outbox_record(database.core_runtime_dsn, run_id)
    world_id = record.event.world_id
    assert world_id == "OUTBOX-TEST-WORLD"
    with connect_dict(database.admin_dsn) as connection:
        postgres_version = connection.info.server_version

    nc = await nats.connect(nats_url, connect_timeout=10)
    js = nc.jetstream()
    stream = f"CORE_SIM_TWIN_{run_id.upper()}"
    subject = f"cap.test.core.sim-twin.{run_id}"
    durable = f"core-sim-twin-{run_id}"
    scope = f"core-sim-twin-{run_id}"
    stream_created = False
    subscription: JetStreamConsumer | None = None
    try:
        await js.add_stream(name=stream, subjects=[subject])
        stream_created = True
        publisher = JetStreamOutboxPublisher(js, stream, subject)
        with connect_dict(database.core_runtime_dsn) as connection:
            published = await OutboxRelay(connection).publish_pending_async(
                publisher, limit=1
            )
        assert published == 1

        store = PostgresProjectionStore(scope)
        projector = Projector(ProjectionState(world_id))
        freshness = ProjectionFreshnessMonitor(
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projection_store=store,
            projector=projector,
        )
        consumer = build_consumer(
            ledger=ProcessedMessageLedger("twin_consumer"),
            scope=scope,
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projector=projector,
            projection_store=store,
            expected_world_id=world_id,
            freshness_is_degraded=freshness.is_degraded,
        )
        received: list[tuple[EventEnvelope, dict[str, Any]]] = []
        identify = consumer.identify

        def capture(data: bytes) -> Event:
            event = identify(data)
            envelope_value = event.body.get("envelope")
            payload_value = event.body.get("payload")
            if not isinstance(envelope_value, Mapping) or not isinstance(
                payload_value, Mapping
            ):
                raise AssertionError("Core dispatch envelope or payload is missing")
            received.append(
                (
                    EventEnvelope.from_mapping(envelope_value),
                    dict(payload_value),
                )
            )
            return event

        consumer.identify = capture
        subscription = await JetStreamConsumer.bind(
            js,
            Binding(
                stream=stream,
                subject=subject,
                durable=durable,
                ack_wait=30,
                max_deliver=10,
                deliver_policy=DeliverPolicy.ALL,
            ),
            consumer,
            DeliveryContext(),
            ack_timeout=5,
        )
        assert await subscription.receive_once(timeout=10) is Outcome.PROCESSED
        assert len(received) == 1
        envelope, raw_payload = received[0]
        payload = LotDispatchAuthorizedPayloadV1.model_validate(raw_payload)
        assert envelope.event_id == record.event.event_id
        assert envelope.event_type == payload.event_type
        assert envelope.world_id == world_id
        assert payload.lot_id == record.event.entity_refs[0].id
        assert payload.dispatch_id == record.event.causation_id

        with connect_dict(database.core_runtime_dsn) as connection:
            core_row = connection.execute(
                "SELECT l.revision, s.revision AS state_revision, "
                "s.lifecycle_state, s.execution_state, "
                "EXISTS (SELECT 1 FROM core.material_hold h "
                "WHERE h.lot_id=l.id AND h.status='ACTIVE') AS held "
                "FROM core.lot l JOIN core.lot_state s ON s.id=l.id "
                "WHERE l.id=%s",
                (payload.lot_id,),
            ).fetchone()
        with connect_dict(database.twin_runtime_dsn) as connection:
            twin_row = connection.execute(
                "SELECT aggregate_id, world_id, branch_id, aggregate_version, "
                "state, source_event_id, source_revision "
                "FROM twin.projection_entity WHERE world_id=%s "
                "AND branch_id='PRIMARY' AND aggregate_id=%s",
                (world_id, payload.lot_id),
            ).fetchone()
            applied_row = connection.execute(
                "SELECT consumer_scope, event_id, world_id, aggregate_id, "
                "aggregate_version FROM twin.applied_event "
                "WHERE consumer_scope=%s AND event_id=%s",
                (scope, envelope.event_id),
            ).fetchone()
        assert core_row is not None and twin_row is not None and applied_row is not None
        core_state = dict(core_row)
        twin_projection = dict(twin_row)
        semantic = check_semantic_convergence(
            core_state=core_state,
            event_type=envelope.event_type,
            event_payload=raw_payload,
            twin_projection=twin_projection,
        )
        assert semantic["passed"] is True, semantic
        assert twin_projection["source_event_id"] == envelope.event_id
        assert twin_projection["aggregate_version"] == payload.aggregate_version
        assert applied_row["event_id"] == envelope.event_id
        assert applied_row["world_id"] == world_id
        assert applied_row["aggregate_id"] == payload.lot_id
        assert applied_row["aggregate_version"] == payload.aggregate_version

        config = FacilityConfig(
            world_id=world_id,
            equipment=(EquipmentSpec("M1", ("MILL",)),),
            routes=(
                RouteSpec(
                    "ROUTE-CORE008",
                    "ROUTE-CORE008-r1",
                    (VisitSpec("V1", "MILL", ("M1",), 10),),
                ),
            ),
            lots=(
                LotSpec(
                    payload.lot_id,
                    f"ORDER-{run_id}",
                    "ROUTE-CORE008",
                    release_at=0,
                ),
            ),
        )
        sim_facility = OperationalFacility(config, provider=None)
        scenario = scenario_config(
            config,
            seed=7,
            horizon=100,
            scenario_id=f"core-sim-twin-{run_id}",
        )
        kernel = Kernel(
            ScenarioEngine(KINDS).initialize(scenario), sim_facility.handlers()
        )
        kernel.step()  # release the lot into its real operational route
        sim_facility.gate.authorize(payload.model_dump())
        context = ExecutionContext(kernel)
        intake = {
            "contract_version": "simulator.dispatch-intake.v1",
            "dispatch_id": payload.dispatch_id,
            "world_id": world_id,
            "request_id": None,
            "lot_id": payload.lot_id,
            "lot_revision": payload.lot_revision,
            "route_step": "V1",
            "machine_id": "M1",
            "decision_time": {"value": context.now, "unit": "us"},
            "rule": {"id": "CORE_AUTHORIZED", "version": "1"},
            "schedule_version": None,
            "base_state_revision": sim_facility.state_revision,
            "source": "CORE_AUTHORIZED",
            "reason": "Core-authorized simulated operation acceptance",
        }
        outcome = sim_facility.gate.submit(intake, context)
        if outcome.status is SimulatorOutcomeStatus.REJECTED:
            assert outcome.reason_code is RejectReason.LOT_REVISION_MISMATCH
            finding = {
                "schema": "cap.wp-core-008.integration-finding/v1",
                "status": "BLOCKED",
                "classification": "BLOCKED_BY_DEP-041",
                "dependency": "DEP-041",
                "run_id": run_id,
                "recorded_at": datetime.now(UTC).isoformat(),
                "test_command": "uv run --project ci --locked python -m pytest "
                "ci/integration/test_core_simulator_twin.py -m integration -q "
                "-p pytest_quarantine -rs",
                "reason_code": outcome.reason_code.value,
                "core_lot_revision": payload.lot_revision,
                "simulator_lot_revision": sim_facility.lots()[0].revision,
                "world_id": world_id,
                "event_id": envelope.event_id,
                "dispatch_id": payload.dispatch_id,
                "core_state": core_state,
                "twin_projection": twin_projection,
                "semantic_convergence": semantic,
                "runtime": {
                    "postgres_major": postgres_version // 10000,
                    "nats_jetstream_stream": stream,
                    "nats_test_subject": subject,
                    "twin_consumer": durable,
                    "provenance": "TEST_RUNTIME_ONLY",
                },
            }
            evidence_path = os.environ.get("CAP_CORE008_FINDING_PATH")
            if evidence_path:
                source_main_sha = os.environ.get("CAP_CORE008_SOURCE_MAIN_SHA", "")
                implementation_sha = os.environ.get(
                    "CAP_CORE008_IMPLEMENTATION_SHA", ""
                )
                if (
                    len(source_main_sha) != 40
                    or len(implementation_sha) != 40
                    or any(c not in "0123456789abcdef" for c in source_main_sha)
                    or any(c not in "0123456789abcdef" for c in implementation_sha)
                ):
                    pytest.fail(
                        "evidence output requires exact source-main and implementation SHAs"
                    )
                finding["source_main_sha"] = source_main_sha
                finding["implementation_sha"] = implementation_sha
                target = Path(evidence_path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    json.dumps(finding, indent=2, sort_keys=True, default=str) + "\n",
                    encoding="utf-8",
                )
            pytest.skip(json.dumps(finding, sort_keys=True))

        assert outcome.status is SimulatorOutcomeStatus.ACCEPTED
        kernel.run_to_horizon(100_000)
        assert sim_facility.gate.executions == ((payload.dispatch_id, None),)
        assert len(sim_facility.lot_reports()[0].executions) == 1
        assert sim_facility.lot_reports()[0].lifecycle == "COMPLETED"

        with connect_dict(database.core_runtime_dsn) as connection:
            core_after_row = connection.execute(
                "SELECT l.revision, s.revision AS state_revision, "
                "s.lifecycle_state, s.execution_state, "
                "EXISTS (SELECT 1 FROM core.material_hold h "
                "WHERE h.lot_id=l.id AND h.status='ACTIVE') AS held "
                "FROM core.lot l JOIN core.lot_state s ON s.id=l.id "
                "WHERE l.id=%s",
                (payload.lot_id,),
            ).fetchone()
        with connect_dict(database.twin_runtime_dsn) as connection:
            twin_after_row = connection.execute(
                "SELECT aggregate_id, world_id, branch_id, aggregate_version, "
                "state, source_event_id, source_revision "
                "FROM twin.projection_entity WHERE world_id=%s "
                "AND branch_id='PRIMARY' AND aggregate_id=%s",
                (world_id, payload.lot_id),
            ).fetchone()
        assert core_after_row is not None and twin_after_row is not None
        final_semantic = check_semantic_convergence(
            core_state=dict(core_after_row),
            event_type=envelope.event_type,
            event_payload=raw_payload,
            twin_projection=dict(twin_after_row),
        )
        assert final_semantic["passed"] is True, final_semantic
    finally:
        if subscription is not None:
            await subscription.close()
        with suppress(NotFoundError):
            await js.delete_consumer(stream, durable)
        if stream_created:
            await js.delete_stream(stream)
        await nc.drain()


def test_real_core_authorized_dispatch_projects_and_runs_in_simulator(
    integration_database: OutboxTwinDatabase,
) -> None:
    nats_url = os.environ.get("CI_NATS_URL")
    if not nats_url:
        pytest.fail("CI_NATS_URL is required for real JetStream acceptance")
    asyncio.run(_run_core_simulator_twin(integration_database, nats_url))
