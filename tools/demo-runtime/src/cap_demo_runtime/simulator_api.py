"""Authenticated internal Simulator HTTP API for world-context v1 (CHG-157)."""

from __future__ import annotations

from typing import Any

from cap_service_auth import ServiceAuthError, ServiceTokenVerifier
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from manufacturing_simulator.world_context import (
    SIMULATOR_WORLD_CONTEXT_READ_SCOPE,
    InMemoryWorldContextRegistry,
    WorldContextConflictError,
    WorldContextError,
    WorldContextMismatchError,
    WorldContextNotFoundError,
    WorldContextRegistry,
)

from .service_auth import authenticate_service

SIMULATOR_AUDIENCE = "manufacturing-simulator"


def create_simulator_app(
    *,
    service_verifier: ServiceTokenVerifier,
    registry: WorldContextRegistry | None = None,
    allowed_clients: frozenset[str] = frozenset({"cap-ai-intelligence"}),
) -> FastAPI:
    """Create the authenticated Simulator world-context HTTP app."""
    world_registry = (
        registry if registry is not None else InMemoryWorldContextRegistry()
    )
    app = FastAPI(title="CAP Manufacturing Simulator Internal API", version="0.1.0")

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "READY", "service": "manufacturing-simulator"})

    @app.post(
        "/internal/v1/worlds/context/query",
        operation_id="simulatorWorldContextV1",
    )
    def world_context_v1(body: dict[str, Any], request: Request) -> dict[str, object]:
        try:
            principal = authenticate_service(
                service_verifier, request.headers.get("authorization")
            )
            if principal.client_id not in allowed_clients:
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_scope(SIMULATOR_WORLD_CONTEXT_READ_SCOPE)
            principal.require_exact_scopes(
                frozenset({SIMULATOR_WORLD_CONTEXT_READ_SCOPE})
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
                detail="Simulator world context query denied",
            ) from exc

        try:
            return world_registry.query_v1(body)  # type: ignore[attr-defined]
        except WorldContextNotFoundError as exc:
            raise HTTPException(status_code=404, detail=exc.code) from exc
        except (WorldContextMismatchError, WorldContextConflictError) as exc:
            raise HTTPException(status_code=409, detail=exc.code) from exc
        except WorldContextError as exc:
            raise HTTPException(status_code=422, detail=exc.code) from exc

    return app
