"""Authenticated internal HTTP API for durable Validator Evidence retrieval."""

from __future__ import annotations

from typing import Any

from cap_service_auth import ServiceAuthError, ServiceTokenVerifier, bearer_token
from fastapi import FastAPI, HTTPException, Query, Request
from schedule_validator.store import (
    InMemoryValidationEvidenceStore,
    ValidationEvidenceConflict,
    ValidationEvidenceNotFound,
)

VALIDATOR_EVIDENCE_READ_SCOPE = "validator:schedule-evidence:read"
DEFAULT_VALIDATOR_READER_CLIENTS = frozenset(
    {
        "cap-core-schedule-activation-facts-reader",
        "cap-automation-policy-reader",
    }
)


def create_validator_app(
    *,
    store: InMemoryValidationEvidenceStore,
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
        except ValidationEvidenceNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.code) from exc
        except ValidationEvidenceConflict as exc:
            raise HTTPException(status_code=409, detail=exc.code) from exc
        return dict(record.payload)

    return app
