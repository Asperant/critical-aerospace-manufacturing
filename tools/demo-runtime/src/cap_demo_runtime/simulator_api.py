"""Authenticated internal Simulator HTTP API for world-context v1 (CHG-157)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServiceTokenVerifier,
)
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from manufacturing_simulator.world_context import (
    SIMULATOR_WORLD_CONTEXT_READ_SCOPE,
    InMemoryWorldContextRegistry,
    SimulatorWorldKind,
    WorldContextConflictError,
    WorldContextError,
    WorldContextMismatchError,
    WorldContextNotFoundError,
    WorldContextQueryV1,
    WorldContextRecord,
    WorldContextRegistry,
)

from .service_auth import authenticate_service

SIMULATOR_AUDIENCE = "manufacturing-simulator"


class PostgresWorldContextRegistry:
    """Durable PostgreSQL creation-time world classification registry."""

    def __init__(self, dsn: str) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise WorldContextError("SIMULATOR_DSN_REQUIRED")
        self._dsn = dsn

    def _connect(self):
        import psycopg

        return psycopg.connect(self._dsn)

    def register_world(self, record: WorldContextRecord) -> WorldContextRecord:
        """Persist immutable world identity and kind at creation; exact replay is idempotent."""
        with self._connect() as conn, conn.transaction():
            if record.parent_world_id is not None:
                parent = conn.execute(
                    "SELECT 1 FROM simulator.world_context WHERE world_id = %s",
                    (record.parent_world_id,),
                ).fetchone()
                if parent is None:
                    raise WorldContextNotFoundError()
            inserted = conn.execute(
                "INSERT INTO simulator.world_context "
                "(world_id, world_kind, simulation_run_id, branch_id, parent_world_id) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (world_id) DO NOTHING RETURNING world_id",
                (
                    record.world_id,
                    record.world_kind.value,
                    record.simulation_run_id,
                    record.branch_id,
                    record.parent_world_id,
                ),
            ).fetchone()
            if inserted is not None:
                return record
            row = conn.execute(
                "SELECT world_id, world_kind, simulation_run_id, branch_id, parent_world_id "
                "FROM simulator.world_context WHERE world_id = %s",
                (record.world_id,),
            ).fetchone()
            if row is None:
                raise WorldContextConflictError()
            existing = WorldContextRecord(
                world_id=row[0],
                world_kind=SimulatorWorldKind(row[1]),
                simulation_run_id=row[2],
                branch_id=row[3],
                parent_world_id=row[4],
            )
            if existing != record:
                raise WorldContextConflictError()
            return existing

    def fork_world(
        self,
        *,
        parent_world_id: str,
        world_id: str,
        world_kind: SimulatorWorldKind,
        simulation_run_id: str,
        branch_id: str,
    ) -> WorldContextRecord:
        """Fork an isolated child world; forked worlds can never be PRIMARY."""
        if world_kind is SimulatorWorldKind.PRIMARY:
            raise WorldContextError("FORKED_WORLD_CANNOT_BE_PRIMARY")
        record = WorldContextRecord(
            world_id=world_id,
            world_kind=world_kind,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            parent_world_id=parent_world_id,
        )
        return self.register_world(record)

    def resolve(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
    ) -> WorldContextRecord:
        """Fail closed unless world_id, simulation_run_id, and branch_id all match."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT world_id, world_kind, simulation_run_id, branch_id, parent_world_id "
                "FROM simulator.world_context WHERE world_id = %s",
                (world_id,),
            ).fetchone()
        if row is None:
            raise WorldContextNotFoundError()
        record = WorldContextRecord(
            world_id=row[0],
            world_kind=SimulatorWorldKind(row[1]),
            simulation_run_id=row[2],
            branch_id=row[3],
            parent_world_id=row[4],
        )
        if (
            record.simulation_run_id != simulation_run_id
            or record.branch_id != branch_id
        ):
            raise WorldContextMismatchError()
        return record

    def query_v1(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Validate a v1 query payload and return the exact ``simulator.world-context.v1`` response."""
        query = WorldContextQueryV1.from_mapping(payload)
        record = self.resolve(
            world_id=query.world_id,
            simulation_run_id=query.simulation_run_id,
            branch_id=query.branch_id,
        )
        return record.to_v1_dict()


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


def create_app_from_environment(environ: Mapping[str, str] | None = None) -> FastAPI:
    """Create the authenticated Simulator world-context HTTP app from runtime env."""
    env = os.environ if environ is None else environ
    dsn = env.get("CAP_SIMULATOR_DSN", "").strip()
    issuer = env.get("CAP_SERVICE_AUTH_ISSUER", "").strip()
    jwks_url = env.get("CAP_SERVICE_AUTH_JWKS_URL", "").strip()
    audience = env.get("CAP_SERVICE_AUTH_AUDIENCE", SIMULATOR_AUDIENCE).strip()
    allowed_raw = env.get("CAP_SERVICE_AUTH_ALLOWED_CLIENTS", "cap-ai-intelligence")
    allowed = frozenset(item.strip() for item in allowed_raw.split(",") if item.strip())
    if not dsn or not issuer or not jwks_url or not allowed:
        raise ValueError(
            "CAP_SIMULATOR_DSN, CAP_SERVICE_AUTH_ISSUER, CAP_SERVICE_AUTH_JWKS_URL, and CAP_SERVICE_AUTH_ALLOWED_CLIENTS are required"
        )
    verifier = ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=allowed,
        keys=JwksKeySource(jwks_url),
    )
    return create_simulator_app(
        service_verifier=verifier,
        registry=PostgresWorldContextRegistry(dsn),
        allowed_clients=allowed,
    )
