"""Authenticated internal HTTP API for durable Validator Evidence retrieval."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any, Protocol

from cap_scheduler_store.store import (
    PostgresValidationEvidenceStore,
    open_connection_factory,
)
from cap_scheduler_store.store import (
    ValidationEvidenceConflict as PgValidationEvidenceConflict,
)
from cap_scheduler_store.store import (
    ValidationEvidenceNotFound as PgValidationEvidenceNotFound,
)
from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServiceTokenVerifier,
    bearer_token,
)
from fastapi import FastAPI, HTTPException, Query, Request
from schedule_validator.store import (
    ValidationEvidenceConflict,
    ValidationEvidenceNotFound,
)


class ValidationEvidenceReaderProtocol(Protocol):
    def get(
        self,
        evidence_id: str,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
    ) -> Any: ...

    def list_for_context(
        self,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        limit: int = 10,
    ) -> Any: ...


VALIDATOR_EVIDENCE_READ_SCOPE = "validator:schedule-evidence:read"
DEFAULT_VALIDATOR_READER_CLIENTS = frozenset(
    {
        "cap-core-schedule-activation-facts-reader",
        "cap-automation-policy-reader",
    }
)


def create_validator_app(
    *,
    store: ValidationEvidenceReaderProtocol,
    verifier: ServiceTokenVerifier,
    allowed_clients: frozenset[str] = DEFAULT_VALIDATOR_READER_CLIENTS,
) -> FastAPI:
    """Create the authenticated ScheduleValidator evidence query HTTP app."""
    app = FastAPI(title="CAP Schedule Validator Internal API", version="0.1.0")

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "READY", "service": "schedule-validator"}

    @app.get(
        "/internal/v1/schedule-validation-evidence/{evidence_id}",
        operation_id="getScheduleValidationEvidenceV1",
    )
    def get_validation_evidence(
        evidence_id: str,
        request: Request,
        world_id: str = Query(min_length=1),
        run_id: str = Query(min_length=1),
        branch_id: str = Query(min_length=1),
    ) -> dict[str, Any]:
        try:
            principal = verifier.verify(
                bearer_token(request.headers.get("authorization"))
            )
            if principal.client_id not in allowed_clients:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(VALIDATOR_EVIDENCE_READ_SCOPE)
            principal.require_exact_scopes(frozenset({VALIDATOR_EVIDENCE_READ_SCOPE}))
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
                detail="schedule validation evidence read denied",
            ) from exc

        try:
            record = store.get(
                evidence_id,
                world_id=world_id,
                run_id=run_id,
                branch_id=branch_id,
            )
        except (ValidationEvidenceNotFound, PgValidationEvidenceNotFound) as exc:
            raise HTTPException(status_code=404, detail=exc.code) from exc
        except (ValidationEvidenceConflict, PgValidationEvidenceConflict) as exc:
            raise HTTPException(status_code=409, detail=exc.code) from exc
        return dict(record.payload)

    @app.get(
        "/internal/v1/schedule-validation-evidence",
        operation_id="listScheduleValidationEvidenceV1",
    )
    def list_validation_evidence(
        request: Request,
        world_id: str = Query(min_length=1),
        run_id: str = Query(min_length=1),
        branch_id: str = Query(min_length=1),
        limit: int = Query(default=10, ge=1, le=50),
    ) -> dict[str, Any]:
        try:
            principal = verifier.verify(
                bearer_token(request.headers.get("authorization"))
            )
            if principal.client_id not in allowed_clients:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(VALIDATOR_EVIDENCE_READ_SCOPE)
            principal.require_exact_scopes(frozenset({VALIDATOR_EVIDENCE_READ_SCOPE}))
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
                detail="schedule validation evidence read denied",
            ) from exc

        try:
            records = store.list_for_context(
                world_id=world_id,
                run_id=run_id,
                branch_id=branch_id,
                limit=limit,
            )
        except (ValidationEvidenceConflict, PgValidationEvidenceConflict) as exc:
            raise HTTPException(status_code=409, detail=exc.code) from exc
        return {"items": [dict(record.payload) for record in records]}

    return app


def create_app_from_env(environ: Mapping[str, str] = os.environ) -> FastAPI:
    """Build the authenticated ScheduleValidator FastAPI app from environment variables."""
    dsn = environ.get("CAP_SCHEDULER_DSN", "").strip()
    issuer = environ.get(
        "CAP_SERVICE_AUTH_ISSUER", "http://keycloak:8080/realms/cap-platform"
    ).strip()
    jwks_url = environ.get(
        "CAP_SERVICE_AUTH_JWKS_URL", f"{issuer}/protocol/openid-connect/certs"
    ).strip()
    audience = environ.get("CAP_SERVICE_AUTH_AUDIENCE", "schedule-validator").strip()
    raw_clients = environ.get("CAP_SERVICE_AUTH_ALLOWED_CLIENTS", "").strip()
    allowed_clients = (
        frozenset(c.strip() for c in raw_clients.split(",") if c.strip())
        if raw_clients
        else DEFAULT_VALIDATOR_READER_CLIENTS
    )
    store = PostgresValidationEvidenceStore(open_connection_factory(dsn))
    verifier = ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=allowed_clients,
        keys=JwksKeySource(jwks_url),
    )
    return create_validator_app(
        store=store,
        verifier=verifier,
        allowed_clients=allowed_clients,
    )
