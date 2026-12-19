"""WP-CORE-004 slice 2; real disposable PostgreSQL, restricted runtime role."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import LiteralString
from uuid import uuid4

import psycopg
import pytest
from conftest import Database
from manufacturing_core.approved_rework import (
    ApprovalConsumptionReceiptV1,
    ApprovalVerificationResultV1,
    CoreReworkCommandService,
    ExecuteApprovedReworkDirectiveRequestV1,
    ReworkApprovalBindingV1,
    ReworkAuthorityBindingV1,
    ReworkTargetScopeV1,
    approval_binding_sha256,
)
from manufacturing_core.commands import (
    CommandRejected,
    CommandTarget,
    CommandType,
    FreshnessPrecondition,
    OutcomeStatus,
)
from manufacturing_core.database import connect_runtime
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductionOrder,
    RouteVisit,
    SerializedComponent,
)
from manufacturing_core.enforcement import AuthorizationDenied
from manufacturing_core.migrate import REWORK_TABLES, migrate
from manufacturing_core.repository import CoreRepository
from manufacturing_core.rework import (
    ComponentExecutionHistory,
    ExecutionSegment,
    ProcessExecutionRecord,
    ReworkDirective,
    ReworkExecutionSegment,
)
from manufacturing_core.rework_repository import ReworkHistoryRepository
from psycopg import errors, sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def rework_database(database: Database) -> Iterator[Database]:
    # Separate DB preserves the unchanged initial-schema tests, regardless of
    # collection order. Reuse only the fixture's nonadministrative role identities.
    name = "rework_test_" + uuid4().hex[:12]
    with psycopg.connect(database.admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            admin.execute(
                sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                    sql.Identifier(name), sql.Identifier(database.migration_role)
                )
            )
            settings = replace(
                database,
                admin_dsn=make_conninfo(database.admin_dsn, dbname=name),
                migration_dsn=make_conninfo(database.migration_dsn, dbname=name),
                runtime_dsn=make_conninfo(database.runtime_dsn, dbname=name),
            )
            assert migrate(settings.migration_dsn, settings.runtime_role) is True
            admin.execute(
                sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(
                    sql.Identifier(name), sql.Identifier(database.migration_role)
                )
            )
            yield settings
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture
def rework_connection(
    rework_database: Database,
) -> Iterator[psycopg.Connection[DictRow]]:
    with (
        connect_runtime(rework_database.runtime_dsn) as conn,
        conn.transaction(force_rollback=True),
    ):
        yield conn


def seed(
    conn: psycopg.Connection[DictRow],
) -> tuple[ComponentExecutionHistory, ReworkExecutionSegment]:
    identity = uuid4().hex
    equipment_id, lot_id, component_id = (
        "E-" + identity,
        "L-" + identity,
        "C-" + identity,
    )
    route = ManufacturingRoute(
        id="R-" + identity,
        revision="route-r1",
        visits=tuple(
            RouteVisit(
                id=step,
                revision="visit-r1",
                route_id="R-" + identity,
                operation_class_id=operation,
                equipment_id=equipment_id,
            )
            for step, operation in (("060", "CNC"), ("090", "INSPECTION"))
        ),
    )
    repo = CoreRepository(conn)
    for entity in (
        Equipment(id=equipment_id, revision="equipment-r1"),
        route,
        ProductionOrder(id="O-" + identity, revision="order-r1", route_id=route.id),
        Lot(id=lot_id, revision="lot-r1", order_id="O-" + identity),
        SerializedComponent(id=component_id, revision="component-r1", lot_id=lot_id),
    ):
        repo.insert(entity)

    def executions(prefix: str, hour: int) -> tuple[ProcessExecutionRecord, ...]:
        return tuple(
            ProcessExecutionRecord(
                id=prefix + "-" + identity + "-" + step,
                revision="execution-r1",
                component_id=component_id,
                lot_id=lot_id,
                route_visit_id=step,
                equipment_id=equipment_id,
                started_at=datetime(2026, 10, 24, hour, index * 2, tzinfo=UTC),
                ended_at=datetime(2026, 10, 24, hour, index * 2, tzinfo=UTC)
                + timedelta(minutes=1),
            )
            for index, step in enumerate(("060", "090"))
        )

    original = ComponentExecutionHistory(
        component_id=component_id,
        original=ExecutionSegment(route=route, executions=executions("original", 10)),
    )
    # Same route identity, new historical revision: never overwrite current route.
    rework_route = ManufacturingRoute.model_validate(
        {**route.model_dump(), "revision": "route-r2"}
    )
    segment = ReworkExecutionSegment(
        route=rework_route,
        executions=executions("rework", 11),
        directive=ReworkDirective(
            id="D-" + identity,
            revision="directive-r1",
            component_id=component_id,
            reason="inspection anomaly",
            originating_inspection_id="I-" + identity,
            origin_execution_id=original.original.executions[-1].id,
            return_visit_id="060",
            rework_route_id=route.id,
            rework_route_revision="route-r2",
            related_defect_id="DEFECT-" + identity,
            related_incident_id="INCIDENT-" + identity,
            current_rework_count=0,
            approval_state="APPROVED",
            policy_state="RECORDED_BY_CORE",
        ),
    )
    return original, segment


def counts(conn: psycopg.Connection[DictRow]) -> dict[str, int]:
    result = {}
    for table in REWORK_TABLES:
        row = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM core.{}").format(sql.Identifier(table))
        ).fetchone()
        assert row is not None
        result[table] = row["n"]
    return result


@pytest.mark.parametrize("count", [0, 2**70])
def test_committed_append_round_trip_and_directive_linkage(
    rework_database: Database, count: int
) -> None:
    with connect_runtime(rework_database.runtime_dsn) as conn:
        original, segment = seed(conn)
        data = segment.model_dump()
        data["directive"]["current_rework_count"] = count
        if count:
            data["directive"]["related_defect_id"] = None
            data["directive"]["related_incident_id"] = None
        segment = ReworkExecutionSegment.model_validate(data)
        repo = ReworkHistoryRepository(conn)
        repo.create(original)
        assert repo.append_rework(
            original.component_id, segment
        ) == original.append_rework(segment)
        second_data = segment.model_dump()
        second_data["directive"]["id"] += "-second"
        second_data["directive"]["origin_execution_id"] = segment.executions[-1].id
        second_data["directive"]["current_rework_count"] = count + 1
        for record in second_data["executions"]:
            record["id"] += "-second"
            record["started_at"] += timedelta(hours=1)
            record["ended_at"] += timedelta(hours=1)
        second = ReworkExecutionSegment.model_validate(second_data)
        expected = original.append_rework(segment).append_rework(second)
        assert repo.append_rework(original.component_id, second) == expected
    # A distinct read-only runtime connection reads committed relational records.
    with connect_runtime(rework_database.runtime_dsn) as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        restored = ReworkHistoryRepository(conn).get(original.component_id)
        assert restored == expected
        assert restored is not None
        assert restored.model_dump_json() == expected.model_dump_json()
        linkage = conn.execute(
            "SELECT d.id, d.origin_execution_id, e.component_id FROM core.rework_segment s "
            "JOIN core.rework_directive d ON d.id = s.directive_id "
            "JOIN core.rework_execution e ON e.id = d.origin_execution_id "
            "WHERE s.component_id = %s AND s.position = 1",
            (original.component_id,),
        ).fetchone()
        assert linkage == {
            "id": segment.directive.id,
            "origin_execution_id": segment.directive.origin_execution_id,
            "component_id": original.component_id,
        }
        current = CoreRepository(conn).get(
            ManufacturingRoute, original.original.route.id
        )
        assert current == original.original.route


def test_existing_history_cannot_be_replaced(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    original, segment = seed(rework_connection)
    repo = ReworkHistoryRepository(rework_connection)
    expected = original.append_rework(segment)
    repo.create(expected)
    altered = expected.model_dump()
    altered["original"]["route"]["revision"] = "replacement"
    with pytest.raises(errors.UniqueViolation):
        repo.create(ComponentExecutionHistory.model_validate(altered))
    assert repo.get(original.component_id) == expected
    with pytest.raises(ValueError, match="duplicate rework directive"):
        repo.append_rework(original.component_id, segment)
    assert repo.get(original.component_id) == expected


def test_failed_append_rolls_back_all_partial_rows(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    original, segment = seed(rework_connection)
    repo = ReworkHistoryRepository(rework_connection)
    repo.create(original)
    before = counts(rework_connection)
    invalid = segment.model_dump()
    invalid["executions"][-1]["equipment_id"] = "missing-equipment"
    with pytest.raises(errors.ForeignKeyViolation):
        repo.append_rework(
            original.component_id, ReworkExecutionSegment.model_validate(invalid)
        )
    assert counts(rework_connection) == before
    assert repo.get(original.component_id) == original
    # Failed savepoint did not abort caller transaction; valid retry can append.
    repo.append_rework(original.component_id, segment)
    assert repo.get(original.component_id) == original.append_rework(segment)


def test_failed_create_rolls_back_original_and_rework(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    original, segment = seed(rework_connection)
    repo = ReworkHistoryRepository(rework_connection)
    before = counts(rework_connection)
    invalid = segment.model_dump()
    invalid["executions"][-1]["equipment_id"] = "missing-equipment"
    with pytest.raises(errors.ForeignKeyViolation):
        repo.create(
            original.append_rework(ReworkExecutionSegment.model_validate(invalid))
        )
    assert repo.get(original.component_id) is None
    assert counts(rework_connection) == before


def test_outer_rollback_leaves_no_history(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    original, segment = seed(rework_connection)
    repo = ReworkHistoryRepository(rework_connection)
    before = counts(rework_connection)
    with rework_connection.transaction(force_rollback=True):
        repo.create(original)
        repo.append_rework(original.component_id, segment)
        assert repo.get(original.component_id) == original.append_rework(segment)
    assert repo.get(original.component_id) is None
    assert counts(rework_connection) == before


class ApprovalTransport:
    def __init__(self, *, bad_digest: bool = False, bad_receipt: bool = False) -> None:
        self.bad_digest = bad_digest
        self.bad_receipt = bad_receipt
        self.verify_calls = 0
        self.consume_calls = 0
        self.request = None
        self.verified_at = datetime(2026, 10, 24, 12, tzinfo=UTC)

    def verify(self, request):
        from manufacturing_core.approved_rework import ApprovalVerificationRequestV1

        self.verify_calls += 1
        self.request = ApprovalVerificationRequestV1.model_validate(request)
        verified_request = self.request
        assert verified_request is not None
        binding_digest = approval_binding_sha256(verified_request.binding)
        return ApprovalVerificationResultV1(
            schema_version="approval-verification-result.v1",
            approval_request_id=verified_request.approval_request_id,
            approval_record_ids=("approval-record-1", "approval-record-2"),
            binding_sha256=("0" * 64 if self.bad_digest else binding_digest),
            authenticated_consumer_id=verified_request.authenticated_consumer_id,
            approver_ids=("approver-1", "approver-2"),
            policy_version=verified_request.binding.policy_version,
            expires_at=datetime.fromisoformat(
                verified_request.binding.expires_at.replace("Z", "+00:00")
            ),
            verified_at=self.verified_at,
        )

    def consume(self, request):
        self.consume_calls += 1
        verified_request = self.request
        assert verified_request is not None
        assert request == verified_request
        binding_digest = approval_binding_sha256(verified_request.binding)
        return ApprovalConsumptionReceiptV1(
            schema_version="approval-consumption-receipt.v1",
            consumption_id="consumption-1",
            approval_request_id=verified_request.approval_request_id,
            approval_record_ids=("approval-record-1", "approval-record-2"),
            idempotency_key=(
                "wrong-idempotency"
                if self.bad_receipt
                else verified_request.binding.idempotency_key
            ),
            binding_sha256=binding_digest,
            authenticated_consumer_id=verified_request.authenticated_consumer_id,
            expires_at=datetime.fromisoformat(
                verified_request.binding.expires_at.replace("Z", "+00:00")
            ),
            consumed_at=self.verified_at,
        )


def approved_rework_request(
    conn: psycopg.Connection[DictRow],
    *,
    now: datetime,
    operation_id: str = "CNC",
    expires_at: datetime | None = None,
    idempotency_key: str | None = None,
) -> ExecuteApprovedReworkDirectiveRequestV1:
    original, segment = seed(conn)
    repo = ReworkHistoryRepository(conn)
    repo.create(original)
    directive = segment.directive.model_copy(
        update={"rework_route_revision": original.original.route.revision}
    )
    repo.create_directive(directive)
    assert original.original.route.visits[0].id == directive.return_visit_id
    component_id = original.component_id
    lot_id = segment.executions[0].lot_id
    key = idempotency_key or "idem-" + uuid4().hex
    current_revision = repo.current_component_revision(component_id, lot_id)
    assert current_revision is not None
    instant_expiry = expires_at or now + timedelta(hours=1)
    authority = ReworkAuthorityBindingV1(
        risk_class="R1",
        policy_id="POLICY-REWORK",
        policy_version="policy-v1",
        action_id="ExecuteApprovedReworkDirective",
        action_version=1,
        variant=None,
        authority_level="PROTECTED",
        decision="DUAL_APPROVAL_REQUIRED",
        reason_code="REWORK_REQUIRES_DUAL_APPROVAL",
        hard_human_required=True,
        dual_approval_required=True,
        required_approver_roles=("QUALITY", "ENGINEERING"),
        required_approval_count=2,
    )
    binding = ReworkApprovalBindingV1(
        action_type="ExecuteApprovedReworkDirective.v1",
        directive_id=directive.id,
        directive_revision=directive.revision,
        action_proposal_id="proposal-" + uuid4().hex,
        proposal_revision="proposal-r1",
        recovery_plan_id=None,
        recovery_plan_content_digest=None,
        schedule_candidate_id=None,
        target=component_id,
        world_id="WORLD-REWORK-1",
        base_revision=current_revision,
        decision_context_version="decision-context-v1",
        authority=authority,
        target_scope=ReworkTargetScopeV1(
            target_id=component_id, lot_id=lot_id, component_id=component_id
        ),
        expected_revision=current_revision,
        policy_version=authority.policy_version,
        expires_at=instant_expiry.isoformat(),
        idempotency_key=key,
        route_visit_id=directive.return_visit_id,
        operation_id=operation_id,
        requested_by="requester-1",
    )
    return ExecuteApprovedReworkDirectiveRequestV1(
        command_type=CommandType.EXECUTE_APPROVED_REWORK_DIRECTIVE,
        idempotency_key=key,
        world_id=binding.world_id,
        correlation_id="corr-" + uuid4().hex,
        target=CommandTarget(
            entity_type="SerializedComponent", entity_id=component_id
        ),
        expected=FreshnessPrecondition(expected_revision=current_revision),
        approval_request_id="approval-request-" + uuid4().hex,
        binding=binding,
    )


def assert_query_count(
    connection: psycopg.Connection[DictRow],
    query: LiteralString,
    parameters: tuple[str, ...],
    expected: int,
) -> None:
    row = connection.execute(query, parameters).fetchone()
    assert row is not None
    assert row["n"] == expected


def test_approved_rework_command_is_durable_idempotent_and_append_only(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    now = datetime(2026, 10, 24, 12, tzinfo=UTC)
    request = approved_rework_request(rework_connection, now=now)
    verifier = ApprovalTransport()
    service = CoreReworkCommandService(rework_connection)

    outcome = service.execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        request,
        authenticated_actor_id=request.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=verifier,
        expected_world_id=request.world_id,
        now=now,
    )
    assert outcome.status is OutcomeStatus.ACCEPTED
    assert verifier.verify_calls == verifier.consume_calls == 1
    assert verifier.request is not None
    assert verifier.request.model_dump(mode="json")[
        "binding"
    ] == request.binding.model_dump(mode="json")
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.command_idempotency WHERE idempotency_key = %s",
        (request.idempotency_key,),
        1,
    )
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.command_outcome WHERE idempotency_key = %s",
        (request.idempotency_key,),
        1,
    )
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (request.idempotency_key,),
        1,
    )
    history = ReworkHistoryRepository(rework_connection).get(
        request.binding.target_scope.component_id or ""
    )
    assert history is not None and history.rework == ()

    replay = service.execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        request,
        authenticated_actor_id=request.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=verifier,
        expected_world_id=request.world_id,
        now=now + timedelta(days=2),
    )
    assert replay.outcome_id == outcome.outcome_id
    assert verifier.verify_calls == verifier.consume_calls == 1
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (request.idempotency_key,),
        1,
    )

    conflicting = request.model_copy(update={"correlation_id": "different-correlation"})
    conflict = service.execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        conflicting,
        authenticated_actor_id=request.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=verifier,
        expected_world_id=request.world_id,
        now=now,
    )
    assert conflict.status is OutcomeStatus.CONFLICT
    assert verifier.verify_calls == verifier.consume_calls == 1
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (request.idempotency_key,),
        1,
    )


def test_approved_rework_rejects_wrong_route_operation_before_hitl(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    now = datetime(2026, 10, 24, 12, tzinfo=UTC)
    request = approved_rework_request(rework_connection, now=now, operation_id="LATHE")
    verifier = ApprovalTransport()
    outcome = CoreReworkCommandService(
        rework_connection
    ).execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        request,
        authenticated_actor_id=request.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=verifier,
        expected_world_id=request.world_id,
        now=now,
    )
    assert outcome.status is OutcomeStatus.REJECTED
    assert outcome.error_code == "ROUTE_OPERATION_MISMATCH"
    assert verifier.verify_calls == verifier.consume_calls == 0
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (request.idempotency_key,),
        0,
    )


def test_approved_rework_rejects_verifier_binding_and_receipt_mismatch(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    now = datetime(2026, 10, 24, 12, tzinfo=UTC)
    request = approved_rework_request(rework_connection, now=now)
    verifier = ApprovalTransport(bad_digest=True)
    outcome = CoreReworkCommandService(
        rework_connection
    ).execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        request,
        authenticated_actor_id=request.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=verifier,
        expected_world_id=request.world_id,
        now=now,
    )
    assert outcome.status is OutcomeStatus.REJECTED
    assert outcome.error_code == "APPROVAL_BINDING_MISMATCH"
    assert verifier.verify_calls == 1 and verifier.consume_calls == 0
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (request.idempotency_key,),
        0,
    )

    second = approved_rework_request(rework_connection, now=now)
    bad_receipt = ApprovalTransport(bad_receipt=True)
    rejected = CoreReworkCommandService(
        rework_connection
    ).execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        second,
        authenticated_actor_id=second.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=bad_receipt,
        expected_world_id=second.world_id,
        now=now,
    )
    assert rejected.status is OutcomeStatus.REJECTED
    assert rejected.error_code == "APPROVAL_RECEIPT_MISMATCH"
    assert bad_receipt.verify_calls == bad_receipt.consume_calls == 1
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (second.idempotency_key,),
        0,
    )


def test_approved_rework_requires_exact_permission_and_authenticated_actor(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    now = datetime(2026, 10, 24, 12, tzinfo=UTC)
    request = approved_rework_request(rework_connection, now=now)
    verifier = ApprovalTransport()
    service = CoreReworkCommandService(rework_connection)

    with pytest.raises(AuthorizationDenied):
        service.execute_approved_rework_directive(
            {"core.rework.*"},
            request,
            authenticated_actor_id=request.binding.requested_by,
            authenticated_consumer_id="manufacturing-core-service",
            verifier=verifier,
            expected_world_id=request.world_id,
            now=now,
        )
    with pytest.raises(CommandRejected, match="ACTOR_BINDING_MISMATCH"):
        service.execute_approved_rework_directive(
            {"core.rework.execute_approved"},
            request,
            authenticated_actor_id="different-authenticated-actor",
            authenticated_consumer_id="manufacturing-core-service",
            verifier=verifier,
            expected_world_id=request.world_id,
            now=now,
        )
    assert verifier.verify_calls == verifier.consume_calls == 0
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.command_idempotency WHERE idempotency_key = %s",
        (request.idempotency_key,),
        0,
    )


def test_approved_rework_rejects_expiry_before_verification(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    now = datetime(2026, 10, 24, 12, tzinfo=UTC)
    request = approved_rework_request(
        rework_connection, now=now, expires_at=now - timedelta(seconds=1)
    )
    verifier = ApprovalTransport()
    outcome = CoreReworkCommandService(
        rework_connection
    ).execute_approved_rework_directive(
        {"core.rework.execute_approved"},
        request,
        authenticated_actor_id=request.binding.requested_by,
        authenticated_consumer_id="manufacturing-core-service",
        verifier=verifier,
        expected_world_id=request.world_id,
        now=now,
    )
    assert outcome.status is OutcomeStatus.REJECTED
    assert outcome.error_code == "APPROVAL_EXPIRED"
    assert verifier.verify_calls == verifier.consume_calls == 0
    assert_query_count(
        rework_connection,
        "SELECT count(*) AS n FROM core.rework_command WHERE idempotency_key = %s",
        (request.idempotency_key,),
        0,
    )


@pytest.mark.parametrize("table", REWORK_TABLES)
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE", "TRUNCATE"])
def test_runtime_cannot_rewrite_history(
    rework_connection: psycopg.Connection[DictRow], table: str, operation: str
) -> None:
    original, segment = seed(rework_connection)
    repo = ReworkHistoryRepository(rework_connection)
    expected = original.append_rework(segment)
    repo.create(expected)
    templates: dict[str, LiteralString] = {
        "UPDATE": "UPDATE core.{} SET component_id = component_id",
        "DELETE": "DELETE FROM core.{}",
        "TRUNCATE": "TRUNCATE core.{}",
    }
    with pytest.raises(errors.InsufficientPrivilege), rework_connection.transaction():
        rework_connection.execute(
            sql.SQL(templates[operation]).format(sql.Identifier(table))
        )
    assert repo.get(original.component_id) == expected


def test_append_requires_existing_history(
    rework_connection: psycopg.Connection[DictRow],
) -> None:
    original, segment = seed(rework_connection)
    repo = ReworkHistoryRepository(rework_connection)
    before = counts(rework_connection)
    assert repo.get(original.component_id) is None
    with pytest.raises(ValueError, match="history does not exist"):
        repo.append_rework(original.component_id, segment)
    assert counts(rework_connection) == before


def test_migration_replay_preserves_base_runner(rework_database: Database) -> None:
    assert migrate(rework_database.migration_dsn, rework_database.runtime_role) is False


def test_migration_checksum_tampering_rejected(rework_database: Database) -> None:
    with psycopg.connect(rework_database.admin_dsn, autocommit=True) as admin:
        checksum = admin.execute(
            "SELECT sha256 FROM core.schema_migration "
            "WHERE version = '0006_rework_history'"
        ).fetchone()
        assert checksum is not None
        admin.execute(
            "UPDATE core.schema_migration SET sha256 = 'tampered' "
            "WHERE version = '0006_rework_history'"
        )
        try:
            with pytest.raises(ValueError, match="checksum"):
                migrate(rework_database.migration_dsn, rework_database.runtime_role)
        finally:
            admin.execute(
                "UPDATE core.schema_migration SET sha256 = %s "
                "WHERE version = '0006_rework_history'",
                (checksum[0],),
            )
