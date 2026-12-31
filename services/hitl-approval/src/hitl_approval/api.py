"""Authenticated HITL request/decision and trusted Core verification API."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, cast
from uuid import uuid4

from cap_approval_audit import (
    ApprovalConnection,
    ApprovalDecision,
    ApprovalRequestSnapshot,
    ApprovalVerificationRequest,
    CreateApprovalRequest,
    PostgresApprovalRecordStore,
    PostgresApprovalRequestStore,
    PostgresApprovalVerifier,
    RequestConflict,
    RequestInsertResult,
    SubmitApprovalDecision,
    approval_connection,
    build_decision_record,
    check_approval_database,
    create_approval_snapshot,
)
from cap_service_auth import (
    ActorContextVerifier,
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
    VerifiedActorContext,
    bearer_token,
)
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from jsonschema import Draft202012Validator

ISSUER = "http://keycloak:8080/realms/cap-platform"
JWKS_URL = f"{ISSUER}/protocol/openid-connect/certs"
AUDIENCE = "hitl-approval-service"
CORE_SCHEDULE_FACTS_AUDIENCE = "hitl-approval-service"
CORE_SCHEDULE_FACTS_CLIENT = "cap-core-schedule-activation-facts-reader"
CORE_SCHEDULE_FACTS_SCOPE = "hitl:approval:read"
ACTOR_ISSUER = "operations-bff"


def _object(value: object, field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HTTPException(422, detail=f"{field} must be an object")
    return dict(cast(Mapping[str, Any], value))


def _json_object(value: object) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as error:
            raise HTTPException(
                503, detail="Stored approval document is malformed"
            ) from error
    return _object(value, "stored value")


def _timestamp(value: object) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise HTTPException(503, detail="Stored approval timestamp is malformed")
    return value.astimezone(UTC)


def _encode_approval_cursor(row: Sequence[object], scope: Mapping[str, str]) -> str:
    created_at = _timestamp(row[8])
    value = {
        "scope": dict(scope),
        "created_at": created_at.isoformat(),
        "approval_request_id": row[0],
    }
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_approval_cursor(
    cursor: str | None, *, expected_scope: Mapping[str, str]
) -> tuple[datetime | None, str | None]:
    if cursor is None:
        return None, None
    try:
        padded = cursor + "=" * ((4 - len(cursor) % 4) % 4)
        value = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if (
            not isinstance(value, dict)
            or set(value) != {"scope", "created_at", "approval_request_id"}
            or value.get("scope") != dict(expected_scope)
            or not isinstance(value.get("created_at"), str)
            or not isinstance(value.get("approval_request_id"), str)
            or not value["approval_request_id"].strip()
        ):
            raise ValueError("cursor shape or scope mismatch")
        created_at = datetime.fromisoformat(value["created_at"])
        if created_at.tzinfo is None or created_at.utcoffset() is None:
            raise ValueError("cursor timestamp is not aware")
        return created_at.astimezone(UTC), value["approval_request_id"]
    except (ValueError, TypeError, KeyError, json.JSONDecodeError, binascii.Error):
        raise HTTPException(422, detail="approval listing cursor is invalid") from None


def _require_service(
    verifier: ServiceTokenVerifier,
    authorization: str | None,
    *,
    client: str | frozenset[str],
    scope: str,
) -> ServicePrincipal:
    try:
        principal = verifier.verify(bearer_token(authorization))
        allowed = frozenset({client}) if isinstance(client, str) else client
        if principal.client_id not in allowed:
            raise ServiceAuthError("CLIENT_NOT_ALLOWED")
        principal.require_scope(scope)
        return principal
    except ServiceAuthError as error:
        status = 403 if error.code == "SCOPE_REQUIRED" else 401
        raise HTTPException(status, detail=error.code) from error


def _require_actor(
    verifier: ActorContextVerifier,
    assertion: str | None,
    *,
    binding: Mapping[str, object],
    correlation_id: str,
) -> VerifiedActorContext:
    try:
        return verifier.verify(
            assertion or "",
            world_id=cast(str, binding.get("world_id")),
            run_id=cast(str, binding.get("run_id")),
            branch_id=cast(str, binding.get("branch_id")),
            correlation_id=correlation_id,
        )
    except (ServiceAuthError, ValueError) as error:
        code = str(error) or "ACTOR_ASSERTION_INVALID"
        raise HTTPException(401, detail=code) from error


async def connection(request: Request) -> AsyncIterator[ApprovalConnection]:
    """Yield one database connection per request from app state."""
    async with approval_connection(request.app.state.database_url) as conn:
        yield conn


def create_app(
    *,
    service_verifier: ServiceTokenVerifier,
    core_schedule_facts_verifier: ServiceTokenVerifier | None = None,
    actor_verifier: ActorContextVerifier,
    database_url: str,
    contract_root: Path,
) -> FastAPI:
    """Build the app from verified runtime configuration; no auth fallback exists."""
    if not database_url:
        raise ValueError("HITL database URL is required")
    create_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v1" / "approval-request-create.v1.schema.json"
            ).read_text()
        )
    )
    decision_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v1" / "approval-decision-submit.v1.schema.json"
            ).read_text()
        )
    )
    decision_command_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v1" / "approval-decision-command.v1.schema.json"
            ).read_text()
        )
    )
    verification_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v2" / "approval-verification-request.v2.schema.json"
            ).read_text()
        )
    )
    request_response_schema = Draft202012Validator(
        json.loads(
            (contract_root / "v1" / "approval-request.v1.schema.json").read_text()
        )
    )
    decision_response_schema = Draft202012Validator(
        json.loads(
            (contract_root / "v1" / "approval-decision.v1.schema.json").read_text()
        )
    )
    verification_response_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v2" / "approval-verification-result.v2.schema.json"
            ).read_text()
        )
    )
    consumption_response_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v1" / "approval-consumption-receipt.v1.schema.json"
            ).read_text()
        )
    )
    request_page_schema = Draft202012Validator(
        json.loads(
            (contract_root / "v1" / "approval-requests-page.v1.schema.json").read_text()
        )
    )
    request_query_schema = Draft202012Validator(
        json.loads(
            (
                contract_root / "v1" / "approval-requests-query.v1.schema.json"
            ).read_text()
        )
    )
    schedule_approval_query_schema = Draft202012Validator(
        json.loads(
            (
                contract_root
                / "v1"
                / "schedule-approval-decision-query.request.v1.schema.json"
            ).read_text()
        )
    )
    schedule_approval_response_schema = Draft202012Validator(
        json.loads(
            (
                contract_root
                / "v1"
                / "schedule-approval-decision-query.response.v1.schema.json"
            ).read_text()
        )
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.ready = False
        try:
            await check_approval_database(database_url)
            app.state.ready = True
            yield
        finally:
            app.state.ready = False

    app = FastAPI(title="HITL Approval Service", version="1.0.0", lifespan=lifespan)
    app.state.database_url = database_url

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "LIVE"}

    @app.get("/health/ready")
    async def ready(request: Request) -> dict[str, str]:
        if not getattr(request.app.state, "ready", False):
            raise HTTPException(503, detail="approval persistence is unavailable")
        return {"status": "READY"}

    @app.post("/internal/v1/approval-requests", status_code=201)
    async def create_request(
        body: dict[str, Any],
        conn: Annotated[ApprovalConnection, Depends(connection)],
        authorization: str | None = Header(default=None),
        actor_assertion: str | None = Header(default=None, alias="X-Cap-Actor-Context"),
        correlation_id: str = Header(alias="X-Correlation-ID"),
    ) -> dict[str, Any]:
        principal = _require_service(
            service_verifier,
            authorization,
            client=frozenset({"cap-automation-approval", "cap-operations-bff"}),
            scope="hitl:approval:create",
        )
        errors = list(create_schema.iter_errors(body))
        if errors:
            raise HTTPException(422, detail="approval request contract is invalid")
        binding = _object(body["binding"], "binding")
        actor = _require_actor(
            actor_verifier,
            actor_assertion,
            binding=binding,
            correlation_id=correlation_id,
        )
        request_id = str(uuid4())
        request_snapshot = create_approval_snapshot(
            command=CreateApprovalRequest(
                body["idempotency_key"],
                binding,
                _object(body["presentation"], "presentation"),
            ),
            authenticated_requester_id=actor.subject,
            actor_assertion_jti=actor.assertion_id,
            request_id=request_id,
        )
        if principal.client_id not in {"cap-automation-approval", "cap-operations-bff"}:
            raise HTTPException(403, detail="request producer is not authorized")
        try:
            async with conn.transaction():
                store = PostgresApprovalRequestStore(conn)
                outcome = await store.create(request_snapshot)
                if outcome is RequestInsertResult.ALREADY_RECORDED:
                    row = await store.get_by_idempotency(
                        actor.subject, body["idempotency_key"]
                    )
                    if row is None or len(row) != 10:
                        raise HTTPException(
                            503, detail="idempotent approval request is unavailable"
                        )
                    request_id = cast(str, row[0])
                    request_snapshot = ApprovalRequestSnapshot(
                        approval_request_id=request_id,
                        requester_id=cast(str, row[1]),
                        actor_assertion_jti=cast(str, row[2]),
                        idempotency_key=cast(str, row[3]),
                        binding_json=json.dumps(
                            row[4], sort_keys=True, separators=(",", ":")
                        ),
                        presentation_json=json.dumps(
                            row[5], sort_keys=True, separators=(",", ":")
                        ),
                        binding_sha256=cast(str, row[6]),
                        request_sha256=cast(str, row[7]),
                        created_at=_timestamp(row[8]),
                        expires_at=_timestamp(row[9]),
                    )
        except RequestConflict as error:
            raise HTTPException(
                409, detail="approval request idempotency conflict"
            ) from error
        return _validate_response(
            request_response_schema, _request_response(request_snapshot)
        )

    @app.get("/internal/v1/approval-requests/{approval_request_id}")
    async def get_request(
        approval_request_id: str,
        conn: Annotated[ApprovalConnection, Depends(connection)],
        authorization: str | None = Header(default=None),
        actor_assertion: str | None = Header(default=None, alias="X-Cap-Actor-Context"),
        correlation_id: str = Header(alias="X-Correlation-ID"),
    ) -> dict[str, Any]:
        _require_service(
            service_verifier,
            authorization,
            client="cap-operations-bff",
            scope="hitl:approval:read",
        )
        row = await PostgresApprovalRequestStore(conn).get(approval_request_id)
        if row is None or len(row) != 10:
            raise HTTPException(404, detail="approval request not found")
        binding = _json_object(row[4])
        actor = _require_actor(
            actor_verifier,
            actor_assertion,
            binding=binding,
            correlation_id=correlation_id,
        )
        if not _is_approval_participant(binding, actor, cast(str, row[1])):
            raise HTTPException(404, detail="approval request not found")
        response = _request_row_response(row)
        records = await conn.execute(
            """SELECT r.record_json, i.idempotency_key
               FROM audit.approval_records AS r
               JOIN audit.approval_decision_idempotency AS i
                 ON i.approval_record_id = r.approval_record_id
               WHERE r.approval_request_id = %s
               ORDER BY r.recorded_at, r.approval_record_id""",
            (approval_request_id,),
        )
        decision_records = [_decision_view(item) async for item in records]
        response["decisions"] = decision_records
        consumed = await conn.execute(
            "SELECT 1 FROM audit.approval_consumptions WHERE approval_request_id = %s",
            (approval_request_id,),
        )
        response["status"] = _request_status(
            binding,
            decision_records,
            await consumed.fetchone() is not None,
            _timestamp(row[9]),
        )
        return _validate_response(request_response_schema, response)

    @app.get("/internal/v1/schedule-approval-decision-facts/{approval_request_id}")
    async def read_schedule_approval_decision_facts(
        approval_request_id: str,
        expires_at: datetime,
        proposal_id: str = Query(min_length=1, max_length=256),
        proposal_revision: str = Query(min_length=1, max_length=256),
        schedule_id: str = Query(min_length=1, max_length=256),
        schedule_revision: str = Query(min_length=1, max_length=256),
        world_id: str = Query(min_length=1, max_length=256),
        run_id: str = Query(min_length=1, max_length=256),
        branch_id: str = Query(min_length=1, max_length=256),
        policy_revision: str = Query(min_length=1, max_length=256),
        authorization: str | None = Header(default=None),
        conn: ApprovalConnection = Depends(connection),  # noqa: B008 - connection is scoped to app creation
    ) -> dict[str, Any]:
        """Read one exact persisted L3 decision for Core activation only.

        The Core reader cannot list requests, create them, decide them, verify
        them for another consumer, or consume them. Query selectors are checked
        against the immutable stored binding and never supply approval facts.
        """
        if core_schedule_facts_verifier is None:
            raise HTTPException(503, detail="schedule approval reader is unavailable")
        principal = _require_service(
            core_schedule_facts_verifier,
            authorization,
            client=CORE_SCHEDULE_FACTS_CLIENT,
            scope=CORE_SCHEDULE_FACTS_SCOPE,
        )
        if principal.scopes != frozenset({CORE_SCHEDULE_FACTS_SCOPE}):
            raise HTTPException(403, detail="schedule approval read scope denied")
        if expires_at.tzinfo is None or expires_at.utcoffset() != UTC.utcoffset(None):
            raise HTTPException(422, detail="approval expiry must be UTC")
        query = {
            "schema_version": "hitl.schedule-approval-decision-query.request.v1",
            "approval_request_id": approval_request_id,
            "proposal_id": proposal_id,
            "proposal_revision": proposal_revision,
            "schedule_id": schedule_id,
            "schedule_revision": schedule_revision,
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "policy_revision": policy_revision,
            "expires_at": expires_at.isoformat(),
        }
        if list(schedule_approval_query_schema.iter_errors(query)):
            raise HTTPException(422, detail="schedule approval query is invalid")
        row = await PostgresApprovalRequestStore(conn).get(approval_request_id)
        if row is None or len(row) != 10:
            raise HTTPException(404, detail="schedule approval request not found")
        binding = _json_object(row[4])
        authority = _object(binding.get("authority"), "authority")
        bound_expiry = binding.get("expires_at")
        try:
            parsed_bound_expiry = (
                datetime.fromisoformat(bound_expiry.replace("Z", "+00:00"))
                if isinstance(bound_expiry, str)
                else None
            )
        except ValueError:
            parsed_bound_expiry = None
        exact_binding = (
            binding.get("action_type") == "ActivateSchedule@v1"
            and binding.get("action_proposal_id") == proposal_id
            and binding.get("proposal_revision") == proposal_revision
            and binding.get("schedule_candidate_id") == schedule_id
            and binding.get("target_revision") == schedule_revision
            and binding.get("world_id") == world_id
            and binding.get("run_id") == run_id
            and binding.get("branch_id") == branch_id
            and binding.get("policy_version") == policy_revision
            and authority.get("policy_version") == policy_revision
            and parsed_bound_expiry is not None
            and parsed_bound_expiry.tzinfo is not None
            and parsed_bound_expiry.utcoffset() == UTC.utcoffset(None)
            and parsed_bound_expiry == expires_at
            and _timestamp(row[9]) == expires_at
        )
        if not exact_binding:
            raise HTTPException(404, detail="schedule approval request not found")
        decision_rows = await conn.execute(
            """SELECT r.record_json, i.idempotency_key
               FROM audit.approval_records AS r
               JOIN audit.approval_decision_idempotency AS i
                 ON i.approval_record_id = r.approval_record_id
               WHERE r.approval_request_id = %s
               ORDER BY r.recorded_at, r.approval_record_id""",
            (approval_request_id,),
        )
        persisted_rows = [row async for row in decision_rows]
        decisions = [_decision_view(item) for item in persisted_rows]
        consumed_rows = await conn.execute(
            "SELECT 1 FROM audit.approval_consumptions WHERE approval_request_id = %s",
            (approval_request_id,),
        )
        consumed = await consumed_rows.fetchone() is not None
        if (
            consumed
            or len(persisted_rows) != 1
            or len(decisions) != 1
            or _request_status(binding, decisions, False, _timestamp(row[9]))
            != "APPROVED"
        ):
            raise HTTPException(409, detail="schedule approval is not current")
        record = _json_object(persisted_rows[0][0])
        actor = _object(record.get("actor"), "actor")
        policy = _object(record.get("policy"), "policy")
        timestamps = _object(record.get("timestamps"), "timestamps")
        decision = decisions[0]
        approved_at = timestamps.get("decided_at")
        if (
            decision.get("decision") != "APPROVED"
            or decision.get("approver_role") != "MANUFACTURING_OPERATIONS"
            or actor.get("actor_type") != "HUMAN"
            or actor.get("principal_id") != decision.get("approver_id")
            or policy.get("version") != policy_revision
            or decision.get("approval_request_id") != approval_request_id
            or not isinstance(approved_at, str)
            or decision.get("approver_id") == row[1]
        ):
            raise HTTPException(409, detail="schedule approval authority is invalid")
        response = {
            "schema_version": "hitl.schedule-approval-decision-query.response.v1",
            "approval_id": approval_request_id,
            "request_revision": 1,
            "binding_sha256": row[6],
            "status": "APPROVED",
            "proposal_id": proposal_id,
            "proposal_revision": proposal_revision,
            "schedule_id": schedule_id,
            "schedule_revision": schedule_revision,
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "policy_revision": policy_revision,
            "requester_id": row[1],
            "approver_id": decision["approver_id"],
            "approver_role": decision["approver_role"],
            "authenticated": True,
            "human": True,
            "approved_at": decision["decided_at"],
            "expires_at": _timestamp(row[9]).isoformat(),
            "decision_id": decision["decision_id"],
        }
        return _validate_response(schedule_approval_response_schema, response)

    @app.get("/internal/v1/approval-requests")
    async def list_requests(
        conn: Annotated[ApprovalConnection, Depends(connection)],
        world_id: str = Query(min_length=1, max_length=256),
        run_id: str = Query(min_length=1, max_length=256),
        branch_id: str = Query(min_length=1, max_length=256),
        status_filter: str = Query(default="ALL", max_length=32),
        limit: int = Query(default=50, ge=1, le=100),
        cursor: str | None = Query(default=None, max_length=2048),
        authorization: str | None = Header(default=None),
        actor_assertion: str | None = Header(default=None, alias="X-Cap-Actor-Context"),
        correlation_id: str = Header(alias="X-Correlation-ID"),
    ) -> dict[str, Any]:
        _require_service(
            service_verifier,
            authorization,
            client="cap-operations-bff",
            scope="hitl:approval:read",
        )
        query_value = {
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "status": status_filter,
            "limit": limit,
            "cursor": cursor,
        }
        if list(request_query_schema.iter_errors(query_value)):
            raise HTTPException(422, detail="approval lifecycle filter is invalid")
        scope = {"world_id": world_id, "run_id": run_id, "branch_id": branch_id}
        actor = _require_actor(
            actor_verifier,
            actor_assertion,
            binding=scope,
            correlation_id=correlation_id,
        )
        cursor_created_at, cursor_request_id = _decode_approval_cursor(
            cursor, expected_scope=scope
        )
        store = PostgresApprovalRequestStore(conn)
        rows = await store.list_visible(
            actor_id=actor.subject,
            actor_roles=tuple(sorted(actor.roles)),
            world_id=world_id,
            run_id=run_id,
            branch_id=branch_id,
            cursor_created_at=cursor_created_at,
            cursor_request_id=cursor_request_id,
            limit=limit + 1,
        )
        scanned = rows[:limit]
        request_ids = [cast(str, row[0]) for row in scanned]
        decisions_by_request: dict[str, list[dict[str, Any]]] = {
            request_id: [] for request_id in request_ids
        }
        consumed_ids: set[str] = set()
        if request_ids:
            decision_rows = await conn.execute(
                """SELECT r.approval_request_id, r.record_json, i.idempotency_key
                   FROM audit.approval_records AS r
                   JOIN audit.approval_decision_idempotency AS i
                     ON i.approval_record_id = r.approval_record_id
                   WHERE r.approval_request_id = ANY(%s::text[])
                   ORDER BY r.recorded_at, r.approval_record_id""",
                (request_ids,),
            )
            async for decision_row in decision_rows:
                decisions_by_request[cast(str, decision_row[0])].append(
                    _decision_view((decision_row[1], decision_row[2]))
                )
            consumption_rows = await conn.execute(
                """SELECT approval_request_id FROM audit.approval_consumptions
                   WHERE approval_request_id = ANY(%s::text[])""",
                (request_ids,),
            )
            async for consumption_row in consumption_rows:
                consumed_ids.add(cast(str, consumption_row[0]))
        items: list[dict[str, Any]] = []
        for row in scanned:
            binding = _json_object(row[4])
            item_status = _request_status(
                binding,
                decisions_by_request[cast(str, row[0])],
                cast(str, row[0]) in consumed_ids,
                _timestamp(row[9]),
            )
            if status_filter != "ALL" and item_status != status_filter:
                continue
            items.append(
                {
                    "approval_request_id": row[0],
                    "request_revision": 1,
                    "requester_id": row[1],
                    "created_at": _timestamp(row[8]).isoformat(),
                    "expires_at": _timestamp(row[9]).isoformat(),
                    "status": item_status,
                    "binding_sha256": row[6],
                    "binding": _approval_list_binding(binding),
                }
            )
        next_cursor = (
            _encode_approval_cursor(scanned[-1], scope)
            if len(rows) > limit and scanned
            else None
        )
        return _validate_response(
            request_page_schema,
            {
                "schema_version": "approval-requests-page.v1",
                "actor_id": actor.subject,
                "scope": scope,
                "status_filter": status_filter,
                "items": items,
                "page": {"limit": limit, "next_cursor": next_cursor},
                "generated_at": datetime.now(UTC).isoformat(),
                "correlation_id": correlation_id,
            },
        )

    @app.post("/internal/v1/approval-requests/{approval_request_id}/decisions")
    async def decide(
        approval_request_id: str,
        body: dict[str, Any],
        conn: Annotated[ApprovalConnection, Depends(connection)],
        authorization: str | None = Header(default=None),
        actor_assertion: str | None = Header(default=None, alias="X-Cap-Actor-Context"),
        correlation_id: str = Header(alias="X-Correlation-ID"),
    ) -> dict[str, Any]:
        _require_service(
            service_verifier,
            authorization,
            client="cap-operations-bff",
            scope="hitl:approval:decide",
        )
        errors = list(decision_schema.iter_errors(body))
        if errors:
            errors = list(decision_command_schema.iter_errors(body))
        if errors:
            raise HTTPException(422, detail="approval decision contract is invalid")
        row = await PostgresApprovalRequestStore(conn).get(approval_request_id)
        if row is None or len(row) != 10:
            raise HTTPException(404, detail="approval request not found")
        binding = _json_object(row[4])
        actor = _require_actor(
            actor_verifier,
            actor_assertion,
            binding=binding,
            correlation_id=correlation_id,
        )
        if not _is_approval_participant(binding, actor, cast(str, row[1])):
            raise HTTPException(404, detail="approval request not found")
        request_row = {
            "approval_request_id": row[0],
            "requester_id": row[1],
            "binding": binding,
            "created_at": _timestamp(row[8]),
        }
        try:
            decision = ApprovalDecision(body["decision"])
            command = SubmitApprovalDecision(
                body["request_revision"],
                body["binding_sha256"],
                body["policy_version"],
                decision,
                body["reason"],
                body["idempotency_key"],
            )
            record = build_decision_record(request_row, command, actor)
        except (ValueError, KeyError) as error:
            raise HTTPException(
                403, detail="approval decision is stale or unauthorized"
            ) from error
        payload = json.dumps(body, sort_keys=True, separators=(",", ":"))
        from hashlib import sha256

        try:
            async with conn.transaction():
                await PostgresApprovalRecordStore(conn).append(record)
                await PostgresApprovalRequestStore(conn).record_decision_key(
                    approval_request_id=approval_request_id,
                    approver_id=actor.subject,
                    idempotency_key=command.idempotency_key,
                    payload_sha256=sha256(payload.encode()).hexdigest(),
                    actor_assertion_jti=actor.assertion_id,
                    approval_record_id=record.approval_record_id,
                    recorded_at=record.decided_at,
                )
        except RequestConflict as error:
            raise HTTPException(
                409, detail="approval decision replay or idempotency conflict"
            ) from error
        return _validate_response(
            decision_response_schema,
            {
                "schema_version": "approval-decision.v1",
                "decision_id": record.approval_record_id,
                "approval_request_id": approval_request_id,
                "request_revision": 1,
                "binding_sha256": record.revision_binding.sha256,
                "decision": record.decision.value,
                "reason": record.decision_reason,
                "idempotency_key": command.idempotency_key,
                "approver_id": record.actor.principal_id,
                "approver_role": record.actor.role,
                "policy_version": record.policy_version,
                "decided_at": record.decided_at.isoformat(),
            },
        )

    @app.post("/internal/v2/approval-verifications")
    async def verify_approval(
        body: dict[str, Any],
        conn: Annotated[ApprovalConnection, Depends(connection)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = _require_service(
            service_verifier,
            authorization,
            client="cap-core-approval",
            scope="hitl:approval:verify",
        )
        errors = list(verification_schema.iter_errors(body))
        if errors:
            raise HTTPException(422, detail="approval verification contract is invalid")
        try:
            request_data = ApprovalVerificationRequest(
                body["approval_request_id"],
                _object(body["binding"], "binding"),
                principal.client_id,
            )
            verified = await PostgresApprovalVerifier(conn).verify(request_data)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(
                403, detail="approval verification failed closed"
            ) from error
        return _validate_response(
            verification_response_schema, _verified_response(verified)
        )

    @app.post("/internal/v2/approval-consumptions")
    async def consume_approval(
        body: dict[str, Any],
        conn: Annotated[ApprovalConnection, Depends(connection)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = _require_service(
            service_verifier,
            authorization,
            client="cap-core-approval",
            scope="hitl:approval:consume",
        )
        errors = list(verification_schema.iter_errors(body))
        if errors:
            raise HTTPException(422, detail="approval consumption contract is invalid")
        try:
            request_data = ApprovalVerificationRequest(
                body["approval_request_id"],
                _object(body["binding"], "binding"),
                principal.client_id,
            )
            async with conn.transaction():
                receipt = await PostgresApprovalVerifier(conn).consume(request_data)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(
                403, detail="approval consumption failed closed"
            ) from error
        return _validate_response(
            consumption_response_schema,
            {
                "schema_version": "approval-consumption-receipt.v1",
                "consumption_id": receipt.consumption_id,
                "approval_request_id": receipt.approval_request_id,
                "approval_record_ids": list(receipt.approval_record_ids),
                "idempotency_key": receipt.idempotency_key,
                "binding_sha256": receipt.binding_sha256,
                "authenticated_consumer_id": receipt.authenticated_consumer_id,
                "expires_at": receipt.expires_at.isoformat(),
                "consumed_at": receipt.consumed_at.isoformat(),
            },
        )

    return app


def _request_response(request: Any) -> dict[str, Any]:
    binding = json.loads(request.binding_json)
    presentation = json.loads(request.presentation_json)
    return {
        "schema_version": "approval-request.v1",
        "approval_request_id": request.approval_request_id,
        "request_revision": 1,
        "requester_id": request.requester_id,
        "created_at": request.created_at.isoformat(),
        "status": "EXPIRED" if datetime.now(UTC) >= request.expires_at else "PENDING",
        "idempotency_key": request.idempotency_key,
        "binding": binding,
        "presentation": presentation,
        "binding_sha256": request.binding_sha256,
        "decisions": [],
    }


def _decision_view(row: Sequence[object]) -> dict[str, Any]:
    if len(row) != 2:
        raise HTTPException(503, detail="Stored approval decision is malformed")
    record = _json_object(row[0])
    actor = _object(record.get("actor"), "actor")
    policy = _object(record.get("policy"), "policy")
    revision = _object(record.get("revision_binding"), "revision_binding")
    timestamps = _object(record.get("timestamps"), "timestamps")
    try:
        return {
            "schema_version": "approval-decision.v1",
            "decision_id": record["approval_record_id"],
            "approval_request_id": record["approval_request_id"],
            "request_revision": 1,
            "binding_sha256": revision["sha256"],
            "decision": record["decision"],
            "reason": record["decision_reason"],
            "idempotency_key": row[1],
            "approver_id": actor["principal_id"],
            "approver_role": actor["role"],
            "policy_version": policy["version"],
            "decided_at": timestamps["decided_at"],
        }
    except KeyError as error:
        raise HTTPException(
            503, detail="Stored approval decision is incomplete"
        ) from error


def _request_status(
    binding: Mapping[str, object],
    decisions: Sequence[Mapping[str, Any]],
    consumed: bool,
    expires_at: datetime,
) -> str:
    if consumed:
        return "CONSUMED"
    if any(item.get("decision") == "REJECTED" for item in decisions):
        return "REJECTED"
    if datetime.now(UTC) >= expires_at:
        return "EXPIRED"
    for outcome, status in (
        ("CHANGES_REQUESTED", "CHANGES_REQUESTED"),
        ("REQUEST_ALTERNATIVE", "REQUEST_ALTERNATIVE"),
    ):
        if any(item.get("decision") == outcome for item in decisions):
            return status
    approved = [item for item in decisions if item.get("decision") == "APPROVED"]
    authority = binding.get("authority")
    if not isinstance(authority, Mapping):
        raise HTTPException(503, detail="Stored approval policy is malformed")
    count = authority.get("required_approval_count")
    roles = authority.get("required_approver_roles")
    dual = authority.get("dual_approval_required")
    if (
        not isinstance(count, int)
        or isinstance(count, bool)
        or not isinstance(roles, list)
        or not isinstance(dual, bool)
    ):
        raise HTTPException(503, detail="Stored approval quorum is malformed")
    by_actor = {item.get("approver_id"): item.get("approver_role") for item in approved}
    selected_roles = set(by_actor.values())
    quorum_met = len(by_actor) >= count and all(
        role in roles for role in selected_roles
    )
    if dual:
        quorum_met = (
            quorum_met and len(selected_roles) == count and selected_roles == set(roles)
        )
    if quorum_met:
        return "APPROVED"
    return "PENDING"


def _validate_response(
    validator: Draft202012Validator, response: dict[str, Any]
) -> dict[str, Any]:
    errors = list(validator.iter_errors(response))
    if errors:
        raise HTTPException(
            503, detail="approval authority produced an invalid contract response"
        )
    return response


def _request_row_response(row: Sequence[object]) -> dict[str, Any]:
    snapshot = type(
        "RequestView",
        (),
        {
            "approval_request_id": row[0],
            "requester_id": row[1],
            "idempotency_key": row[3],
            "binding_json": json.dumps(
                _json_object(row[4]), sort_keys=True, separators=(",", ":")
            ),
            "presentation_json": json.dumps(
                _json_object(row[5]), sort_keys=True, separators=(",", ":")
            ),
            "binding_sha256": row[6],
            "created_at": _timestamp(row[8]),
            "expires_at": _timestamp(row[9]),
        },
    )()
    return _request_response(snapshot)


def _approval_list_binding(binding: Mapping[str, Any]) -> dict[str, Any]:
    """Expose only the bound proposal/target/policy summary in a list page."""
    authority = _object(binding.get("authority"), "authority")
    authority_fields = (
        "risk_class",
        "policy_id",
        "policy_version",
        "action_id",
        "action_version",
        "variant",
        "authority_level",
        "decision",
        "reason_code",
        "hard_human_required",
        "dual_approval_required",
        "required_approver_roles",
        "required_approval_count",
    )
    binding_fields = (
        "action_proposal_id",
        "proposal_revision",
        "recovery_plan_id",
        "recovery_plan_content_digest",
        "schedule_candidate_id",
        "target",
        "target_revision",
        "target_scope",
        "world_id",
        "run_id",
        "branch_id",
        "base_revision",
        "expected_revision",
        "decision_context_version",
        "policy_version",
    )
    try:
        return {
            **{field: binding[field] for field in binding_fields},
            "authority": {field: authority[field] for field in authority_fields},
        }
    except KeyError as error:
        raise HTTPException(
            503, detail="Stored approval summary is incomplete"
        ) from error


def _is_approval_participant(
    binding: Mapping[str, object], actor: VerifiedActorContext, requester_id: str
) -> bool:
    if actor.subject == requester_id:
        return True
    authority = binding.get("authority")
    if not isinstance(authority, Mapping):
        raise HTTPException(503, detail="Stored approval policy is malformed")
    roles = authority.get("required_approver_roles")
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        raise HTTPException(503, detail="Stored approval roles are malformed")
    return bool(actor.roles.intersection(cast(list[str], roles)))


def _verified_response(value: Any) -> dict[str, Any]:
    return {
        "schema_version": "approval-verification-result.v2",
        "approval_request_id": value.approval_request_id,
        "approval_record_ids": list(value.approval_record_ids),
        "binding_sha256": value.binding_sha256,
        "authenticated_consumer_id": value.authenticated_consumer_id,
        "approver_ids": list(value.approver_ids),
        "requester_id": value.requester_id,
        "approvers": [
            {"principal_id": identity, "actor_type": "HUMAN", "role": role}
            for identity, role in zip(
                value.approver_ids, value.approver_roles, strict=True
            )
        ],
        "policy_version": value.policy_version,
        "expires_at": value.expires_at.isoformat(),
        "verified_at": value.verified_at.isoformat(),
        "world_id": value.world_id,
        "run_id": value.run_id,
        "branch_id": value.branch_id,
    }


def app_from_environment() -> FastAPI:
    """Create a production app only when all signing, identity and DB inputs exist."""
    import os

    database_url = os.environ["CAP_HITL_DATABASE_URL"]
    idp_issuer = os.environ.get("CAP_KEYCLOAK_ISSUER", ISSUER)
    jwks_url = os.environ.get("CAP_KEYCLOAK_JWKS_URL", JWKS_URL)
    public_key_path = Path(os.environ["CAP_BFF_ACTOR_CONTEXT_PUBLIC_KEY_FILE"])
    public_key = public_key_path.read_bytes()
    service_verifier = ServiceTokenVerifier(
        issuer=idp_issuer,
        audience=AUDIENCE,
        allowed_clients=frozenset(
            {"cap-automation-approval", "cap-operations-bff", "cap-core-approval"}
        ),
        keys=JwksKeySource(jwks_url),
    )
    core_schedule_facts_verifier = ServiceTokenVerifier(
        issuer=idp_issuer,
        audience=CORE_SCHEDULE_FACTS_AUDIENCE,
        allowed_clients=frozenset({CORE_SCHEDULE_FACTS_CLIENT}),
        keys=JwksKeySource(jwks_url),
    )
    actor_verifier = ActorContextVerifier(
        issuer=ACTOR_ISSUER,
        idp_issuer=idp_issuer,
        audience=AUDIENCE,
        public_key=public_key,
    )
    root = Path(
        os.environ.get(
            "CAP_HITL_CONTRACT_ROOT", "/app/packages/approval-audit/contracts"
        )
    )
    return create_app(
        service_verifier=service_verifier,
        core_schedule_facts_verifier=core_schedule_facts_verifier,
        actor_verifier=actor_verifier,
        database_url=database_url,
        contract_root=root,
    )
