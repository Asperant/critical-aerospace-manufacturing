from __future__ import annotations

import os
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Literal

import psycopg
from cap_observability.propagation import server_span
from cap_service_auth import ServiceAuthError
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from manufacturing_core.authz import (
    CORE_COMMAND_PERMISSIONS,
    evaluate_core_command,
)
from manufacturing_core.authz import (
    Decision as CoreAuthzDecision,
)
from manufacturing_core.commands import (
    DispatchLot,
    OperationalCommandV1,
    PlaceLotOnHold,
)
from manufacturing_core.dispatch_policy_facts_v2 import (
    ROUTE_PATH as DISPATCH_POLICY_FACTS_ROUTE_PATH,
)
from manufacturing_core.dispatch_policy_facts_v2 import (
    DispatchPolicyFactsRequestV2,
    DispatchPolicyFactsUnavailable,
    query_core_dispatch_policy_facts_v2,
)
from manufacturing_core.domain import Lot
from manufacturing_core.event_history_v1 import (
    OPERATION_ID as EVENT_HISTORY_OPERATION_ID,
)
from manufacturing_core.event_history_v1 import (
    ROUTE_PATH as EVENT_HISTORY_ROUTE_PATH,
)
from manufacturing_core.event_history_v1 import (
    EventHistoryError,
    EventHistoryQueryV1,
    EventHistoryRequestV1,
    EventHistoryTrustedContextV1,
    validate_event_history_context,
)
from manufacturing_core.facility_state_http_v1 import (
    OPERATION_ID as FACILITY_STATE_OPERATION_ID,
)
from manufacturing_core.facility_state_http_v1 import (
    OPERATION_VERSION as FACILITY_STATE_OPERATION_VERSION,
)
from manufacturing_core.facility_state_http_v1 import (
    ROUTE_PATH as FACILITY_STATE_ROUTE_PATH,
)
from manufacturing_core.facility_state_http_v1 import (
    FacilityStateQueryError,
    FacilityStateQueryRequestV1,
    TrustedFacilityQueryContextV1,
    bind_core_facility_state_query_v1,
)
from manufacturing_core.facility_state_v1 import (
    FacilitySnapshotQueryError,
    query_core_facility_state_v1,
)
from manufacturing_core.http_context import (
    CORE_ORDER_QUERY_HTTP_CONTEXT,
    CORE_ORDER_QUERY_OPERATION,
    CORE_ORDER_QUERY_VERSION,
    CoreHttpContextError,
    TrustedCoreHttpContext,
    bind_core_order_query_v1,
    execute_core_order_query_v1,
    trace_id_from_traceparent,
)
from manufacturing_core.identity_snapshot_v1 import (
    QueryReferenceError as IdentitySnapshotQueryError,
)
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.observability import (
    CORRELATION_HEADER,
    CoreHealth,
    configure_core_telemetry,
    core_health_report,
    correlation,
    record_http_access,
)
from manufacturing_core.observability import (
    health as core_health,
)
from manufacturing_core.query_v1 import (
    CONTRACT_VERSION as ORDER_QUERY_CONTRACT_VERSION,
)
from manufacturing_core.query_v1 import (
    OrderQueryRequestV1,
    QueryReferenceError,
)
from manufacturing_core.rca_operational_context import (
    RcaOperationalContextRequestV1,
    query_rca_operational_context_v1,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    ScheduleActivationFactsPort,
    ScheduleActivationRejected,
    TrustedScheduleActivationPrincipal,
    accept_schedule_activation,
)
from manufacturing_core.schedule_activation_repository import (
    ScheduleActivationRepository,
)
from manufacturing_core.scheduling_facts_v1 import (
    OPERATION_ID as SCHEDULING_FACTS_OPERATION_ID,
)
from manufacturing_core.scheduling_facts_v1 import (
    OPERATION_VERSION as SCHEDULING_FACTS_OPERATION_VERSION,
)
from manufacturing_core.scheduling_facts_v1 import (
    ROUTE_PATH as SCHEDULING_FACTS_ROUTE_PATH,
)
from manufacturing_core.scheduling_facts_v1 import (
    SchedulingFactsError,
    SchedulingFactsQueryV1,
    SchedulingFactsRequestV1,
    validate_scheduling_facts_context,
)
from manufacturing_core.simulator_history_facts_v1 import (
    OPERATION_ID as SIMULATOR_HISTORY_FACTS_OPERATION_ID,
)
from manufacturing_core.simulator_history_facts_v1 import (
    ROUTE_PATH as SIMULATOR_HISTORY_FACTS_ROUTE_PATH,
)
from manufacturing_core.simulator_history_facts_v1 import (
    SimulatorHistoryFactsRequestV1,
    SimulatorHistoryFactsUnavailable,
    query_simulator_history_facts_v1,
)
from manufacturing_core.transitions import CoreTransitionService
from psycopg.rows import DictRow, dict_row
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
)

from .config import Settings
from .hitl_enforcement import (
    HitlApprovalVerifierProtocol,
    HitlRejectedError,
    HitlUnavailableError,
    HttpHitlApprovalVerifier,
    execute_hitl_enforced_command,
)
from .schedule_activation_facts import (
    ScheduleActivationFactsUnavailable,
    build_schedule_activation_facts_factory,
)
from .schedule_activation_tx import execute_two_phase_schedule_activation
from .service_auth import (
    AI_CORE_ORDER_QUERY_CLIENT_ID,
    AUTOMATION_POLICY_READER_CLIENT_ID,
    DISPATCH_LOT_CLIENT_ID,
    DISPATCH_LOT_SCOPE,
    DISPATCH_POLICY_FACTS_READ_SCOPE,
    FACILITY_STATE_READ_SCOPE,
    ORDER_QUERY_CLIENT_IDS,
    ORDER_QUERY_READ_SCOPE,
    RCA_OPERATIONAL_CONTEXT_READ_SCOPE,
    SCHEDULE_ACTIVATION_CLIENT_ID,
    SCHEDULE_ACTIVATION_SCOPE,
    SIMULATOR_HISTORY_CLIENT_ID,
    SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE,
    SIMULATOR_HISTORY_LIFECYCLE_READER_CLIENT_ID,
    SIMULATOR_IDENTITY_READ_SCOPE,
    ServiceAuthConfigError,
    authenticate_service,
    core_approval_credentials,
    core_service_verifier,
)


def _connect(settings: Settings) -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(
        settings.pg_dsn, row_factory=dict_row, connect_timeout=10
    )


def _event_id(connection: psycopg.Connection[Any], command_id: str) -> str | None:
    row = connection.execute(
        "SELECT event_id FROM core.outbox WHERE event->>'causation_id' = %s "
        "ORDER BY created_at DESC LIMIT 1",
        (command_id,),
    ).fetchone()
    return None if row is None else row["event_id"]


class _ScheduleActivationBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.schedule-activation.v1"]
    command_id: str = Field(min_length=1, pattern=r"^\S+$")
    idempotency_key: str = Field(min_length=1, pattern=r"^\S+$")
    world_id: str = Field(min_length=1, pattern=r"^\S+$")
    proposal_id: str = Field(min_length=1, pattern=r"^\S+$")
    schedule_id: str = Field(min_length=1, pattern=r"^\S+$")
    schedule_revision: str = Field(min_length=1, pattern=r"^\S+$")
    run_id: str = Field(min_length=1, pattern=r"^\S+$")
    branch_id: str = Field(min_length=1, pattern=r"^\S+$")
    validator_evidence_id: str = Field(min_length=1, pattern=r"^\S+$")
    validator_evidence_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    approval_id: str = Field(min_length=1, pattern=r"^\S+$")
    policy_revision: str = Field(min_length=1, pattern=r"^\S+$")
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def require_utc_expiry(cls, value: datetime) -> datetime:
        offset = value.utcoffset()
        if value.tzinfo is None or offset is None or offset.total_seconds() != 0:
            raise ValueError("expires_at must be UTC")
        return value

    def to_request(self) -> ActivateScheduleRequest:
        return ActivateScheduleRequest(
            command_id=self.command_id,
            idempotency_key=self.idempotency_key,
            world_id=self.world_id,
            proposal_id=self.proposal_id,
            schedule_id=self.schedule_id,
            schedule_revision=self.schedule_revision,
            run_id=self.run_id,
            branch_id=self.branch_id,
            validator_evidence_id=self.validator_evidence_id,
            validator_evidence_digest=self.validator_evidence_digest,
            approval_id=self.approval_id,
            policy_revision=self.policy_revision,
            expires_at=self.expires_at,
        )


def create_app(
    *,
    schedule_activation_facts_factory: Callable[
        [psycopg.Connection[DictRow]], ScheduleActivationFactsPort
    ]
    | None = None,
    hitl_verifier: HitlApprovalVerifierProtocol | None = None,
    require_hitl_approval: bool | None = None,
) -> FastAPI:
    settings = Settings.from_env()
    service_verifier = core_service_verifier()
    http_facts_factory = (
        None
        if schedule_activation_facts_factory is not None
        else build_schedule_activation_facts_factory()
    )
    hitl_url = os.environ.get("CAP_CORE_HITL_URL", "").strip()
    hitl_enforced = (
        bool(hitl_url) or hitl_verifier is not None or require_hitl_approval is True
    )
    active_hitl_verifier: HitlApprovalVerifierProtocol | None = hitl_verifier
    hitl_config_error = False
    if hitl_enforced and active_hitl_verifier is None:
        if not hitl_url:
            hitl_config_error = True
        else:
            try:
                verify_creds, consume_creds = core_approval_credentials()
                active_hitl_verifier = HttpHitlApprovalVerifier(
                    base_url=hitl_url,
                    verify_credentials=verify_creds,
                    consume_credentials=consume_creds,
                )
            except ServiceAuthConfigError:
                hitl_config_error = True
    permissions = tuple(
        value.strip()
        for value in os.environ.get(
            "CAP_CORE_PERMISSIONS", "core.lot.place_hold"
        ).split(",")
        if value.strip()
    )
    telemetry = configure_core_telemetry()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            telemetry.shutdown()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def observe(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        try:
            correlation_id = correlation(request.headers.get(CORRELATION_HEADER))
        except ValueError:
            correlation_id = correlation(None)
        request.state.correlation_id = correlation_id
        started = time.perf_counter()
        status = 500
        # WP-OBS-002: Core is internal; it continues the caller's W3C trace, so the
        # events a command writes carry that trace to their consumers.
        with server_span(f"HTTP {request.method}", dict(request.headers)) as span:
            try:
                response = await call_next(request)
                status = response.status_code
                response.headers[CORRELATION_HEADER] = correlation_id
                return response
            finally:
                route = request.scope.get("route")
                span.update_name(
                    f"{request.method} {getattr(route, 'path', None) or 'unmatched'}"
                )
                span.set_attribute("http.response.status_code", status)
                record_http_access(
                    correlation_id=correlation_id,
                    method=request.method,
                    route=getattr(route, "path", None) or "unmatched",
                    operation_id=getattr(route, "operation_id", None),
                    status=status,
                    duration_ms=(time.perf_counter() - started) * 1000,
                )

    @app.get("/healthz")
    def healthz(request: Request) -> JSONResponse:
        result: CoreHealth = core_health(
            settings.pg_dsn,
            correlation_id=request.state.correlation_id,
        )
        report = core_health_report(
            environment=telemetry.resource["deployment.environment.name"],
            database_status=result.status,
            correlation_id=result.correlation_id,
        )
        return JSONResponse(
            report,
            status_code=200 if result.status == "READY" else 503,
            headers={"Cache-Control": "no-store"},
        )

    @app.get(
        FACILITY_STATE_ROUTE_PATH,
        operation_id=FACILITY_STATE_OPERATION_ID,
    )
    def facility_state_snapshot(  # pyright: ignore[reportUnusedFunction]
        world_id: str,
        request: Request,
        simulation_run_id: str | None = None,
        branch_id: str | None = None,
        as_of_mode: Literal["CURRENT", "AS_OF"] = Query(...),
        as_of: datetime | None = None,
    ) -> dict[str, object]:
        """Authenticated, read-only Core facts for Twin snapshot projection.

        Only trusted auth/trace middleware may attach the context object. The
        handler does not inspect caller identity, actor, permission or trace
        headers, and it is deliberately unavailable until that middleware has
        authenticated the service principal.
        """
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            principal.require_scope(FACILITY_STATE_READ_SCOPE)
            if principal.scopes != frozenset({FACILITY_STATE_READ_SCOPE}):
                raise ServiceAuthError("SCOPE_SET_MISMATCH")
        except ServiceAuthError as exc:
            raise HTTPException(
                status_code=403
                if exc.code in {"SCOPE_REQUIRED", "SCOPE_SET_MISMATCH"}
                else 401,
                detail="authenticated service required",
            ) from exc
        trusted_context = TrustedFacilityQueryContextV1(
            service_identity=principal.client_id,
            authorized_scopes=principal.scopes,
            delegated_actor=None,
            world_id=world_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            as_of_mode=as_of_mode,
            as_of=as_of,
            correlation_id=request.state.correlation_id,
            causation_id=None,
            trace_id=request.state.correlation_id,
        )
        if world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        try:
            query = FacilityStateQueryRequestV1(
                contract_version="core.facility-state-query.v1",
                world_id=world_id,
                simulation_run_id=simulation_run_id,
                branch_id=branch_id,
                as_of_mode=as_of_mode,
                as_of=as_of,
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail="facility query contract rejected"
            ) from exc
        try:
            bound = bind_core_facility_state_query_v1(
                query,
                operation_id=FACILITY_STATE_OPERATION_ID,
                operation_version=FACILITY_STATE_OPERATION_VERSION,
                path_world_id=world_id,
                trusted_context=trusted_context,
            )
        except FacilityStateQueryError as exc:
            raise HTTPException(
                status_code=403, detail="facility query denied"
            ) from exc
        try:
            with _connect(settings) as connection, connection.transaction():
                result = query_core_facility_state_v1(bound, connection)
        except FacilitySnapshotQueryError as exc:
            status = 409 if exc.code == "HISTORICAL_SNAPSHOT_UNAVAILABLE" else 503
            raise HTTPException(
                status_code=status, detail="facility snapshot unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="facility snapshot unavailable"
            ) from exc
        return result.as_contract()

    @app.post(
        SCHEDULING_FACTS_ROUTE_PATH,
        operation_id=SCHEDULING_FACTS_OPERATION_ID,
    )
    def scheduling_facts_v1(  # pyright: ignore[reportUnusedFunction]
        world_id: str, body: dict[str, object], request: Request
    ) -> dict[str, object]:
        """Return the exact Core facts needed to rebuild SchedulingSnapshot.

        This is a read-only query over a repeatable-read transaction. Only the
        authenticated Twin service with its exact optional read grant can use
        it; request identity and scope headers are never trusted.
        """
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
        except ServiceAuthError as exc:
            raise HTTPException(
                status_code=(503 if exc.code == "SIGNING_KEYS_UNAVAILABLE" else 401),
                detail="authenticated Twin service required",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        try:
            query = SchedulingFactsRequestV1.model_validate(body)
            validate_scheduling_facts_context(
                query,
                operation_id=SCHEDULING_FACTS_OPERATION_ID,
                operation_version=SCHEDULING_FACTS_OPERATION_VERSION,
                path_world_id=world_id,
                expected_world_id=settings.world_id,
                service_identity=principal.client_id,
                authorized_scopes=principal.scopes,
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail="scheduling facts query rejected"
            ) from exc
        except SchedulingFactsError as exc:
            status = 409 if exc.code == "WORLD_SCOPE_MISMATCH" else 403
            raise HTTPException(
                status_code=status, detail="scheduling facts query denied"
            ) from exc
        try:
            with _connect(settings) as connection, connection.transaction():
                connection.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
                result = SchedulingFactsQueryV1(connection).read(query)
        except SchedulingFactsError as exc:
            raise HTTPException(
                status_code=503, detail="scheduling facts unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="scheduling facts unavailable"
            ) from exc
        return result

    @app.post(EVENT_HISTORY_ROUTE_PATH, operation_id=EVENT_HISTORY_OPERATION_ID)
    def event_history_v1(  # pyright: ignore[reportUnusedFunction]
        world_id: str, body: dict[str, object], request: Request
    ) -> dict[str, object]:
        """Return one bounded page of retained Core events for Twin rebuild."""
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
        except ServiceAuthError as exc:
            raise HTTPException(
                status_code=(503 if exc.code == "SIGNING_KEYS_UNAVAILABLE" else 401),
                detail="authenticated Twin service required",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        try:
            query = EventHistoryRequestV1.model_validate(body)
            validate_event_history_context(
                query,
                path_world_id=world_id,
                configured_world_id=settings.world_id,
                context=EventHistoryTrustedContextV1(
                    service_identity=principal.client_id,
                    authorized_scopes=principal.scopes,
                ),
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail="event history query rejected"
            ) from exc
        except EventHistoryError as exc:
            status = (
                409
                if exc.code
                in {
                    "WORLD_SCOPE_MISMATCH",
                    "CURSOR_SCOPE_MISMATCH",
                    "CURSOR_AFTER_REPLAY_BOUNDARY",
                }
                else 403
            )
            raise HTTPException(
                status_code=status, detail="event history query denied"
            ) from exc
        try:
            with _connect(settings) as connection, connection.transaction():
                connection.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
                result = EventHistoryQueryV1(connection).read(query)
        except EventHistoryError as exc:
            raise HTTPException(
                status_code=503, detail="event history unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="event history unavailable"
            ) from exc
        return result

    @app.get(
        "/internal/v1/worlds/{world_id}/orders/{order_id}",
        operation_id="coreOrderQueryV1",
    )
    def order_query_v1(  # pyright: ignore[reportUnusedFunction]
        world_id: str, order_id: str, request: Request
    ) -> JSONResponse:
        """Expose the canonical read-only order closure to exact read clients.

        World is an explicit route scope and is checked against both the
        deployment and authenticated request context. The canonical order
        query has no Simulator run/branch selector; its entities remain Core
        state and keep their own revisions. A dedicated capability is required
        so facility-state reads do not implicitly grant order/genealogy access.
        """
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id not in ORDER_QUERY_CLIENT_IDS:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(ORDER_QUERY_READ_SCOPE)
            principal.require_exact_scopes(frozenset({ORDER_QUERY_READ_SCOPE}))
        except ServiceAuthError as exc:
            status = (
                503
                if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                else 401
                if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                else 403
            )
            raise HTTPException(
                status_code=status, detail="Core order query denied"
            ) from exc
        if world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        try:
            if (
                request.headers.get("x-cap-context-version")
                != CORE_ORDER_QUERY_HTTP_CONTEXT
            ):
                raise CoreHttpContextError("HTTP_CONTEXT_VERSION_REQUIRED")
            correlation_id = request.headers.get("x-correlation-id", "")
            causation_id = request.headers.get("x-causation-id")
            traceparent = request.headers.get("traceparent")
            source_raw = request.headers.get("x-source-timestamp", "")
            source_timestamp = datetime.fromisoformat(source_raw.replace("Z", "+00:00"))
            if (
                not correlation_id.strip()
                or (causation_id is not None and not causation_id.strip())
                or source_timestamp.utcoffset() != UTC.utcoffset(source_timestamp)
            ):
                raise CoreHttpContextError("HTTP_CONTEXT_INVALID")
            trace_id = trace_id_from_traceparent(traceparent)
            received_at = datetime.now(UTC)
            query = OrderQueryRequestV1(
                contract_version=ORDER_QUERY_CONTRACT_VERSION,
                order_id=order_id,
            )
            bound = bind_core_order_query_v1(
                operation_id=CORE_ORDER_QUERY_OPERATION,
                operation_version=CORE_ORDER_QUERY_VERSION,
                request=query,
                request_world_id=world_id,
                trusted_context=TrustedCoreHttpContext(
                    world_id=world_id,
                    correlation_id=correlation_id,
                    causation_id=causation_id,
                    trace_id=trace_id,
                    time_context=source_timestamp,
                    traceparent=traceparent,
                    source_timestamp=source_timestamp,
                    received_at=received_at,
                ),
            )
        except (ValueError, ValidationError, CoreHttpContextError) as exc:
            raise HTTPException(
                status_code=422, detail="Core order query contract rejected"
            ) from exc
        try:
            with _connect(settings) as connection, connection.transaction():
                result = execute_core_order_query_v1(CoreRepository(connection), bound)
        except QueryReferenceError as exc:
            status = 404 if exc.code == "ORDER_NOT_FOUND" else 503
            raise HTTPException(
                status_code=status, detail="Core order query unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="Core order query unavailable"
            ) from exc
        response_payload = result.model_dump(mode="json")
        source_timestamp = bound.context.source_timestamp
        core_processed_at = bound.context.received_at
        if source_timestamp is None or core_processed_at is None:
            raise HTTPException(status_code=500, detail="Core time binding unavailable")
        response_payload["request_context"] = {
            "context_version": CORE_ORDER_QUERY_HTTP_CONTEXT,
            "world_id": world_id,
            "correlation_id": bound.context.correlation_id,
            "causation_id": bound.context.causation_id,
            "trace_id": bound.context.trace_id,
            "traceparent": bound.context.traceparent,
            "source_timestamp": source_timestamp.isoformat().replace("+00:00", "Z"),
            "core_processed_at": core_processed_at.isoformat().replace("+00:00", "Z"),
        }
        return JSONResponse(
            response_payload,
            headers={
                "X-Core-Processed-At": core_processed_at.isoformat().replace(
                    "+00:00", "Z"
                )
            },
        )

    @app.post(
        "/internal/v1/rca-operational-context/query",
        operation_id="coreRcaOperationalContextV1",
    )
    def rca_operational_context_v1(  # pyright: ignore[reportUnusedFunction]
        body: dict[str, Any], request: Request
    ) -> dict[str, object]:
        """Expose persisted Core QualityExcursion associations for RCA v2."""
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id != AI_CORE_ORDER_QUERY_CLIENT_ID:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(RCA_OPERATIONAL_CONTEXT_READ_SCOPE)
            principal.require_exact_scopes(
                frozenset({RCA_OPERATIONAL_CONTEXT_READ_SCOPE})
            )
        except ServiceAuthError as exc:
            status = (
                503
                if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                else 401
                if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                else 403
            )
            raise HTTPException(
                status_code=status,
                detail="Core RCA operational context query denied",
            ) from exc
        try:
            query = RcaOperationalContextRequestV1.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail="Core RCA operational context request rejected",
            ) from exc
        try:
            with _connect(settings) as connection:
                result = query_rca_operational_context_v1(
                    connection,
                    query,
                    trusted_permissions=frozenset(principal.scopes),
                )
        except PermissionError as exc:
            raise HTTPException(
                status_code=403,
                detail="Core RCA operational context query denied",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Core RCA operational context query unavailable",
            ) from exc
        return result.model_dump(mode="json")

    @app.get(
        DISPATCH_POLICY_FACTS_ROUTE_PATH,
        operation_id="coreDispatchPolicyFactsV2",
    )
    def dispatch_policy_facts_v2(  # pyright: ignore[reportUnusedFunction]
        world_id: str, request: Request
    ) -> dict[str, object]:
        """Expose only Core-owned lot and persisted active-schedule facts."""
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id != AUTOMATION_POLICY_READER_CLIENT_ID:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(DISPATCH_POLICY_FACTS_READ_SCOPE)
            principal.require_exact_scopes(
                frozenset({DISPATCH_POLICY_FACTS_READ_SCOPE})
            )
        except ServiceAuthError as exc:
            status = (
                503
                if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                else 401
                if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                else 403
            )
            raise HTTPException(
                status_code=status, detail="Core dispatch facts query denied"
            ) from exc
        if world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        try:
            query = DispatchPolicyFactsRequestV2.model_validate(
                dict(request.query_params)
            )
            if query.world_id != world_id:
                raise ValueError("path and body world differ")
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="dispatch facts query rejected"
            ) from exc
        environment_id = os.environ.get("CAP_ENVIRONMENT", "").strip()
        if not environment_id:
            raise HTTPException(
                status_code=503, detail="Core environment binding unavailable"
            )
        try:
            with _connect(settings) as connection, connection.transaction():
                result = query_core_dispatch_policy_facts_v2(
                    connection,
                    query,
                    deployment_environment_id=environment_id,
                )
        except DispatchPolicyFactsUnavailable as exc:
            status = (
                409
                if exc.code
                in {
                    "ENVIRONMENT_BINDING_MISMATCH",
                    "WORLD_BINDING_MISMATCH",
                    "ACTIVE_PROPOSAL_MISMATCH",
                }
                else 503
            )
            raise HTTPException(
                status_code=status, detail="dispatch facts unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="dispatch facts unavailable"
            ) from exc
        return result.model_dump(mode="json")

    @app.post("/v1/simulator/identity-snapshot")
    def simulator_identity_snapshot(  # pyright: ignore[reportUnusedFunction]
        body: dict[str, object], request: Request
    ) -> dict[str, object]:
        """Read the exact Core identity closure for Simulator history binding.

        This is the single read-only operation granted to cap-simulator-history.
        The context fields are query selectors, not evidence that a Simulator
        run corresponds to Core state. Core returns its canonical identities
        and content digest; the Simulator owns and verifies its own run facts.
        """
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id != SIMULATOR_HISTORY_CLIENT_ID:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(SIMULATOR_IDENTITY_READ_SCOPE)
            principal.require_exact_scopes(frozenset({SIMULATOR_IDENTITY_READ_SCOPE}))
        except ServiceAuthError as exc:
            status = (
                503
                if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                else 401
                if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                else 403
            )
            raise HTTPException(
                status_code=status, detail="Core identity query denied"
            ) from exc
        try:
            query = SimulatorIdentitySnapshotRequestV1.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail="Core identity query contract rejected"
            ) from exc
        if query.world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        try:
            # The query port begins its own repeatable-read transaction so it can
            # verify and read the exact Core identity closure on one idle connection.
            with _connect(settings) as connection:
                result = query_simulator_identity_snapshot_v1(
                    CoreRepository(connection), query
                )
        except IdentitySnapshotQueryError as exc:
            raise HTTPException(
                status_code=404, detail="Core identity reference unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="Core identity snapshot unavailable"
            ) from exc
        return result.model_dump(mode="json")

    @app.post(
        SIMULATOR_HISTORY_FACTS_ROUTE_PATH,
        operation_id=SIMULATOR_HISTORY_FACTS_OPERATION_ID,
    )
    def simulator_history_lifecycle_dispatch_facts(
        body: dict[str, object], request: Request
    ) -> dict[str, object]:
        """Read exact Core lifecycle and committed DispatchLot correspondence.

        Run and branch values are echoed as request context only. Core does not
        infer Simulator operation identity or Simulator-local revisions.
        """
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id != SIMULATOR_HISTORY_LIFECYCLE_READER_CLIENT_ID:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE)
            principal.require_exact_scopes(
                frozenset({SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE})
            )
        except ServiceAuthError as exc:
            status = (
                503
                if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                else 401
                if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                else 403
            )
            raise HTTPException(
                status_code=status, detail="Core history facts query denied"
            ) from exc
        try:
            query = SimulatorHistoryFactsRequestV1.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail="Core history facts query contract rejected"
            ) from exc
        if query.world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        try:
            with _connect(settings) as connection:
                result = query_simulator_history_facts_v1(
                    connection,
                    query,
                    expected_world_id=settings.world_id,
                )
        except SimulatorHistoryFactsUnavailable as exc:
            status = (
                404
                if exc.code
                in {
                    "ORDER_LOT_FACTS_UNAVAILABLE",
                    "DISPATCH_EVENT_MISSING_OR_AMBIGUOUS",
                }
                else 409
                if exc.code
                in {
                    "WORLD_BINDING_MISMATCH",
                    "CORE_REVISION_OR_ROUTE_MISMATCH",
                    "DISPATCH_EVENT_BINDING_MISMATCH",
                }
                else 503
            )
            raise HTTPException(
                status_code=status, detail="Core history facts unavailable"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="Core history facts unavailable"
            ) from exc
        return result.model_dump(mode="json")

    @app.post("/v1/schedules/activate", operation_id="activateSchedule")
    def activate_schedule(
        body: _ScheduleActivationBody, request: Request, response: Response
    ) -> dict[str, object]:
        """Authenticate the exact activation service, then resolve server facts.

        The endpoint has no fallback fact source. Until the deployment composes
        Scheduler, Validator, HITL and policy readers, it fails closed with 503.
        No validation, role, policy or current-state assertion from the request
        body is treated as evidence.
        """
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id != SCHEDULE_ACTIVATION_CLIENT_ID:
                raise HTTPException(status_code=403, detail="Core authorization denied")
            principal.require_scope(SCHEDULE_ACTIVATION_SCOPE)
            if principal.scopes != frozenset({SCHEDULE_ACTIVATION_SCOPE}):
                raise ServiceAuthError("SCOPE_SET_MISMATCH")
            command_permission = CORE_COMMAND_PERMISSIONS["ActivateSchedule"]
            if (
                evaluate_core_command((command_permission,), "ActivateSchedule")
                is not CoreAuthzDecision.ALLOW
            ):
                raise HTTPException(status_code=403, detail="Core authorization denied")
        except ServiceAuthError as exc:
            status = (
                503
                if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                else 401
                if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                else 403
            )
            raise HTTPException(
                status_code=status, detail="Core authorization denied"
            ) from exc
        if body.world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        if schedule_activation_facts_factory is None and http_facts_factory is None:
            raise HTTPException(
                status_code=503, detail="schedule activation facts unavailable"
            )
        try:
            req_model = body.to_request()
            trusted_principal = TrustedScheduleActivationPrincipal(
                client_id=principal.client_id,
                scopes=principal.scopes,
            )
            if schedule_activation_facts_factory is not None:
                with _connect(settings) as connection, connection.transaction():
                    fact, created = accept_schedule_activation(
                        req_model,
                        principal=trusted_principal,
                        facts=schedule_activation_facts_factory(connection),
                        writer=ScheduleActivationRepository(connection),
                        correlation_id=request.state.correlation_id,
                        now=datetime.now(UTC),
                    )
            else:
                assert http_facts_factory is not None
                facts_port = http_facts_factory(None, req_model)  # type: ignore[arg-type]
                fact, created = execute_two_phase_schedule_activation(
                    connect=lambda: _connect(settings),
                    facts_port=facts_port,
                    request=req_model,
                    principal=trusted_principal,
                    correlation_id=request.state.correlation_id,
                    writer_factory=ScheduleActivationRepository,
                    hitl_verifier=active_hitl_verifier,
                )
        except ScheduleActivationFactsUnavailable as exc:
            raise HTTPException(
                status_code=503, detail="schedule activation facts unavailable"
            ) from exc
        except ScheduleActivationRejected as exc:
            raise HTTPException(
                status_code=409, detail="schedule activation rejected"
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=409, detail="schedule activation conflict"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="schedule activation unavailable"
            ) from exc
        response.status_code = 201 if created else 200
        return {
            "created": created,
            "world_id": fact.world_id,
            "schedule_id": fact.schedule_id,
            "schedule_revision": fact.schedule_revision,
            "activation_id": body.command_id,
            "correlation_id": request.state.correlation_id,
        }

    @app.post("/v1/commands")
    def command(body: dict[str, object], request: Request) -> dict[str, object]:
        approval_request_id: Any = None
        approval_binding: Any = None
        command_body: Any = body
        if "command" in body or "approval_request_id" in body or "binding" in body:
            if set(body.keys()) != {"command", "approval_request_id", "binding"}:
                raise HTTPException(
                    status_code=400, detail="approval command envelope rejected"
                )
            command_body = body["command"]
            approval_request_id = body["approval_request_id"]
            approval_binding = body["binding"]
        try:
            parsed = TypeAdapter(OperationalCommandV1).validate_python(  # pyright: ignore[reportArgumentType]
                command_body
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=400, detail="command contract rejected"
            ) from exc
        if not isinstance(parsed, PlaceLotOnHold | DispatchLot):
            raise HTTPException(
                status_code=501, detail="demo supports hold and dispatch commands only"
            )
        if parsed.world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        command_permissions = permissions
        if isinstance(parsed, DispatchLot):
            try:
                principal = authenticate_service(
                    service_verifier, request.headers.get("authorization")
                )
                if principal.client_id != DISPATCH_LOT_CLIENT_ID:
                    raise HTTPException(
                        status_code=403, detail="Core authorization denied"
                    )
                principal.require_scope(DISPATCH_LOT_SCOPE)
                if principal.scopes != frozenset({DISPATCH_LOT_SCOPE}):
                    raise ServiceAuthError("SCOPE_SET_MISMATCH")
            except ServiceAuthError as exc:
                status = (
                    503
                    if exc.code == "SIGNING_KEYS_UNAVAILABLE"
                    else 401
                    if exc.code in {"BEARER_TOKEN_REQUIRED", "INVALID_TOKEN"}
                    else 403
                )
                raise HTTPException(
                    status_code=status, detail="Core authorization denied"
                ) from exc
            command_permissions = (CORE_COMMAND_PERMISSIONS["DispatchLot"],)
        if hitl_enforced:
            if hitl_config_error or active_hitl_verifier is None:
                raise HTTPException(
                    status_code=503, detail="HITL approval verifier unavailable"
                )
            if approval_request_id is None or approval_binding is None:
                raise HTTPException(status_code=403, detail="HITL approval required")
        try:
            with _connect(settings) as connection:
                if hitl_enforced:
                    assert active_hitl_verifier is not None
                    outcome = execute_hitl_enforced_command(
                        connection,
                        permissions=command_permissions,
                        command=parsed,
                        approval_request_id=approval_request_id,
                        binding=approval_binding,
                        verifier=active_hitl_verifier,
                        expected_world_id=settings.world_id,
                    )
                else:
                    service = CoreTransitionService(connection)
                    if isinstance(parsed, PlaceLotOnHold):
                        outcome = service.place_lot_on_hold(
                            permissions,
                            parsed,
                            expected_world_id=settings.world_id,
                        )
                    else:
                        outcome = service.dispatch_lot(
                            command_permissions,
                            parsed,
                            resource_available=True,
                            expected_world_id=settings.world_id,
                        )
                event_id = _event_id(connection, str(parsed.command_id))
        except HitlRejectedError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except HitlUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=403, detail="Core authorization denied"
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="Core database unavailable"
            ) from exc
        return {
            "command_id": str(outcome.command_id),
            "outcome_id": str(outcome.outcome_id),
            "status": outcome.status.value,
            "world_id": outcome.world_id,
            "correlation_id": outcome.correlation_id,
            "event_id": event_id,
            "effect_verification": outcome.effect_verification.value,
            "error_code": outcome.error_code,
            "detail": outcome.detail,
        }

    @app.post("/v1/demo/lots")
    def prepare_demo_lot(body: dict[str, object]) -> dict[str, object]:
        """Provision one isolated presenter lot inside the Core boundary.

        This is a narrow fixture-preparation surface for Demo Lab.  It creates
        only explicitly namespaced ``DEMO-LAB-*`` lots and never deletes or
        resets existing manufacturing data.  The subsequent hold and dispatch
        requests still pass through the normal Core command path below.
        """
        lot_id = body.get("lot_id")
        if not isinstance(lot_id, str) or not re.fullmatch(
            r"DEMO-LAB-[A-F0-9]{12}", lot_id
        ):
            raise HTTPException(status_code=422, detail="invalid demo lot identity")
        with _connect(settings) as connection, connection.transaction():
            repository = CoreRepository(connection)
            existing = repository.get(Lot, lot_id)
            if existing is None:
                repository.insert(
                    Lot(id=lot_id, revision=f"{lot_id}-r1", order_id="DEMO-ORDER-001")
                )
                connection.execute(
                    "UPDATE core.lot_state SET lifecycle_state='IN_PRODUCTION', "
                    "execution_state='QUEUED' WHERE id=%s",
                    (lot_id,),
                )
            row = connection.execute(
                "SELECT l.id, l.revision, s.lifecycle_state, s.execution_state, "
                "EXISTS (SELECT 1 FROM core.material_hold h "
                "WHERE h.lot_id=l.id AND h.status='ACTIVE') AS held "
                "FROM core.lot l JOIN core.lot_state s ON s.id=l.id WHERE l.id=%s",
                (lot_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=503, detail="demo lot preparation failed")
        return {"world_id": settings.world_id, **dict(row)}

    @app.get("/v1/lots/{lot_id}")
    def lot(lot_id: str) -> dict[str, object]:
        with _connect(settings) as connection:
            row = connection.execute(
                "SELECT l.id, l.revision, s.lifecycle_state, s.execution_state, "
                "EXISTS (SELECT 1 FROM core.material_hold h WHERE h.lot_id=l.id AND h.status='ACTIVE') AS held "
                "FROM core.lot l JOIN core.lot_state s ON s.id=l.id WHERE l.id=%s",
                (lot_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="lot not found")
        return {"world_id": settings.world_id, **dict(row)}

    @app.get("/v1/showcase/{lot_id}")
    def showcase(
        lot_id: str,
        world_id: str = Query(settings.world_id, min_length=1, pattern=r"\S"),
    ) -> dict[str, object]:
        """Internal demo read boundary for persisted Core facts only."""
        if world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        with _connect(settings) as connection:
            hold = connection.execute(
                "SELECT o.outcome_id, o.command_id, o.command_type, o.status, "
                "o.world_id, o.correlation_id, i.causation_id, o.error_code, "
                "o.detail, o.created_at "
                "FROM core.command_outcome o "
                "JOIN core.command_idempotency i ON i.command_id=o.command_id "
                "WHERE i.target_type='Lot' AND i.target_id=%s "
                "AND i.world_id=%s AND o.command_type='PlaceLotOnHold' "
                "ORDER BY o.created_at DESC LIMIT 1",
                (lot_id, world_id),
            ).fetchone()
            dispatch = connection.execute(
                "SELECT o.outcome_id, o.command_id, o.command_type, o.status, "
                "o.world_id, o.correlation_id, i.causation_id, o.error_code, "
                "o.detail, o.created_at "
                "FROM core.command_outcome o "
                "JOIN core.command_idempotency i ON i.command_id=o.command_id "
                "WHERE i.target_type='Lot' AND i.target_id=%s "
                "AND i.world_id=%s AND o.command_type='DispatchLot' "
                "ORDER BY o.created_at DESC LIMIT 1",
                (lot_id, world_id),
            ).fetchone()
            outbox = connection.execute(
                "SELECT outbox_id, event_id, event_type, publication_status, "
                "aggregate_version, world_id, correlation_id, causation_id, "
                "occurred_at, created_at "
                "FROM core.outbox WHERE aggregate_id=%s AND world_id=%s "
                "ORDER BY created_at DESC LIMIT 1",
                (lot_id, world_id),
            ).fetchone()
            observability = connection.execute(
                "SELECT "
                "(SELECT count(*) FROM core.command_outcome WHERE world_id=%s) AS commands, "
                "(SELECT count(*) FROM core.outbox WHERE world_id=%s AND publication_status='PUBLISHED') AS published_events, "
                "(SELECT count(*) FROM core.material_hold h "
                "JOIN core.command_idempotency i ON i.command_id=h.placed_command_id "
                "WHERE h.status='ACTIVE' AND i.world_id=%s) AS active_holds",
                (world_id, world_id, world_id),
            ).fetchone()
        return {
            "world_id": world_id,
            "lot_id": lot_id,
            "hold_command": None if hold is None else dict(hold),
            "dispatch_attempt": None if dispatch is None else dict(dispatch),
            "outbox": None if outbox is None else dict(outbox),
            "observability": {} if observability is None else dict(observability),
        }

    @app.get("/internal/v1/effects/{command_id}")
    def read_command_effect(
        command_id: str,
        world_id: str = Query(settings.world_id, min_length=1, pattern=r"\S"),
    ) -> dict[str, object]:
        """Read-only Core command outcome & outbox event lookup for Automation reconciliation."""
        if world_id != settings.world_id:
            raise HTTPException(status_code=409, detail="world scope rejected")
        with _connect(settings) as connection:
            row = connection.execute(
                "SELECT o.outcome_id, o.command_id::text AS command_id, "
                "o.command_type, o.status, "
                "o.world_id, i.idempotency_key, i.target_type, i.target_id, "
                "'sha256:' || i.command_fingerprint AS command_digest, "
                "(SELECT ob.event_id FROM core.outbox ob "
                " WHERE ob.causation_id = o.command_id::text "
                " AND ob.world_id = o.world_id "
                " ORDER BY ob.created_at DESC LIMIT 1) AS event_id "
                "FROM core.command_outcome o "
                "JOIN core.command_idempotency i ON i.command_id = o.command_id "
                "WHERE o.command_id::text = %s AND o.world_id = %s "
                "ORDER BY o.created_at DESC LIMIT 1",
                (command_id, world_id),
            ).fetchone()
        if row is None:
            return {
                "status": "NOT_FOUND",
                "command_id": command_id,
                "world_id": world_id,
            }
        return dict(row)

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "cap_demo_runtime.core_api:create_app", host="0.0.0.0", port=8081, factory=True
    )
