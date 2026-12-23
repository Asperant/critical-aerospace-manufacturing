"""Authenticated, read-only access to persisted immutable Vision observations.

The query returns only an observation payload that is already committed to the
Vision transactional outbox. It does not read image bytes, Oracle state, labels,
or Core/Scheduler/Simulator data. Cross-service operation identity is joined by
the M3 consumer from canonical Core/Simulator route-visit facts.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

from cap_event_consumer.database import connect_runtime
from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
    bearer_token,
)
from fastapi import FastAPI, HTTPException, Query, Request

VISION_ISSUER = "http://keycloak:8080/realms/cap-platform"
VISION_JWKS_URL = f"{VISION_ISSUER}/protocol/openid-connect/certs"
VISION_AUDIENCE = "vision-service"
VISION_READ_CLIENT = "cap-simulator-history-vision-reader"
AI_VISION_READ_CLIENT = "cap-ai-vision-reader"
VISION_READ_ALLOWED_CLIENTS = frozenset({VISION_READ_CLIENT, AI_VISION_READ_CLIENT})
VISION_READ_SCOPE = "vision:inspection-observation:read"
OBSERVATION_SUBJECT = "vision.inspection-observation.v1"
QUERY_CONTRACT = "vision.inspection-observation-query.v1"
MAX_READ_AGE_SECONDS = 86_400


class ObservationQueryError(ValueError):
    """A requested observation is missing, stale, or not exactly bound."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ObservationBinding:
    observation_id: str
    world_id: str
    simulation_run_id: str
    branch_id: str
    serialized_component_id: str
    serialized_component_revision: str
    route_visit_id: str
    maximum_age_seconds: int


class ConnectionLike(Protocol):
    def __enter__(self) -> ConnectionLike: ...
    def __exit__(self, *args: object) -> object: ...
    def transaction(self) -> Any: ...
    def execute(self, statement: str, params: tuple[object, ...] = ()) -> Any: ...


class VerifierLike(Protocol):
    def verify(self, token: str) -> ServicePrincipal: ...


class Connect(Protocol):
    def __call__(self) -> ConnectionLike: ...


def _instant(value: object) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ObservationQueryError("OBSERVATION_TIMESTAMP_INVALID")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise ObservationQueryError("OBSERVATION_TIMESTAMP_INVALID") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ObservationQueryError("OBSERVATION_TIMESTAMP_INVALID")
    return parsed.astimezone(UTC)


class ObservationReader:
    """Read one exact persisted event using a read-only database transaction."""

    def __init__(
        self,
        connect: Connect,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._connect = connect
        self._clock = clock

    def read(self, binding: ObservationBinding) -> dict[str, object]:
        if not 1 <= binding.maximum_age_seconds <= MAX_READ_AGE_SECONDS:
            raise ObservationQueryError("MAXIMUM_AGE_INVALID")
        try:
            with self._connect() as connection, connection.transaction():
                connection.execute("SET TRANSACTION READ ONLY")
                row = connection.execute(
                    "SELECT event_id, subject, payload FROM "
                    "vision.inspection_observation_outbox WHERE event_id = %s",
                    (binding.observation_id,),
                ).fetchone()
        except ObservationQueryError:
            raise
        except Exception as error:
            raise ObservationQueryError("OBSERVATION_STORE_UNAVAILABLE") from error
        if row is None:
            raise ObservationQueryError("OBSERVATION_NOT_FOUND")
        if row["event_id"] != binding.observation_id:
            raise ObservationQueryError("OBSERVATION_ID_MISMATCH")
        if row["subject"] != OBSERVATION_SUBJECT:
            raise ObservationQueryError("OBSERVATION_SUBJECT_MISMATCH")
        wrapped_raw = row["payload"]
        if not isinstance(wrapped_raw, Mapping):
            raise ObservationQueryError("OBSERVATION_PAYLOAD_INVALID")
        wrapped = cast(Mapping[str, object], wrapped_raw)
        observation = wrapped.get("payload")
        if not isinstance(observation, Mapping):
            raise ObservationQueryError("OBSERVATION_PAYLOAD_INVALID")
        obs = cast(Mapping[str, object], observation)
        subject = obs.get("subject")
        context = obs.get("context")
        pipeline = obs.get("pipeline_identity")
        inference = obs.get("inference")
        if not all(
            isinstance(value, Mapping)
            for value in (subject, context, pipeline, inference)
        ):
            raise ObservationQueryError("OBSERVATION_BINDING_INCOMPLETE")
        bound_subject = cast(Mapping[str, object], subject)
        bound_context = cast(Mapping[str, object], context)
        bound_pipeline = cast(Mapping[str, object], pipeline)
        bound_inference = cast(Mapping[str, object], inference)
        expected = {
            "observation_id": binding.observation_id,
            "world_id": binding.world_id,
            "simulation_run_id": binding.simulation_run_id,
            "branch_id": binding.branch_id,
            "serialized_component_id": binding.serialized_component_id,
            "serialized_component_revision": binding.serialized_component_revision,
            "route_visit_id": binding.route_visit_id,
        }
        actual = {
            "observation_id": obs.get("observation_id"),
            "world_id": bound_context.get("world_id"),
            "simulation_run_id": bound_context.get("simulation_run_id"),
            "branch_id": bound_context.get("branch_id"),
            "serialized_component_id": bound_subject.get("serialized_component_id"),
            "serialized_component_revision": bound_subject.get(
                "serialized_component_revision"
            ),
            "route_visit_id": bound_subject.get("route_visit_id"),
        }
        if actual != expected:
            raise ObservationQueryError("OBSERVATION_BINDING_MISMATCH")
        if (
            obs.get("schema_version") != 1
            or obs.get("event_type") != "vision.inspection-observation"
        ):
            raise ObservationQueryError("OBSERVATION_CONTRACT_UNSUPPORTED")
        models_raw = bound_pipeline.get("models")
        if (
            not isinstance(models_raw, list)
            or not models_raw
            or not all(
                isinstance(item, Mapping) for item in cast(list[object], models_raw)
            )
            or not all(
                isinstance(bound_pipeline.get(name), str) and bound_pipeline.get(name)
                for name in ("preprocessing_version", "threshold_policy_version")
            )
        ):
            raise ObservationQueryError("PIPELINE_PROVENANCE_INCOMPLETE")
        started_at = _instant(bound_inference.get("started_at"))
        completed_at = _instant(bound_inference.get("completed_at"))
        now = self._clock().astimezone(UTC)
        if started_at > completed_at or completed_at > now + timedelta(seconds=30):
            raise ObservationQueryError("OBSERVATION_TIMESTAMP_INVALID")
        if now - completed_at > timedelta(seconds=binding.maximum_age_seconds):
            raise ObservationQueryError("OBSERVATION_STALE")
        return {
            "contract": QUERY_CONTRACT,
            "observation_id": binding.observation_id,
            "observation_revision": "vision.inspection-observation.v1",
            "world_id": binding.world_id,
            "simulation_run_id": binding.simulation_run_id,
            "branch_id": binding.branch_id,
            "serialized_component_id": binding.serialized_component_id,
            "serialized_component_revision": binding.serialized_component_revision,
            "route_visit_id": binding.route_visit_id,
            "pipeline_identity": dict(bound_pipeline),
            "source_timestamp": started_at.isoformat().replace("+00:00", "Z"),
            "completed_at": completed_at.isoformat().replace("+00:00", "Z"),
            "observation": dict(obs),
        }


def observation_reader_verifier(
    environ: Mapping[str, str] = os.environ,
) -> ServiceTokenVerifier:
    issuer = environ.get("CAP_VISION_READ_ISSUER", "")
    jwks = environ.get("CAP_VISION_READ_JWKS_URL", "")
    audience = environ.get("CAP_VISION_READ_AUDIENCE", "")
    client = environ.get("CAP_VISION_READ_CLIENT_ID", "").strip()
    allowed_raw = environ.get("CAP_VISION_READ_ALLOWED_CLIENTS", "").strip()
    allowed_clients: frozenset[str]
    if allowed_raw:
        allowed_clients = frozenset(
            item.strip() for item in allowed_raw.split(",") if item.strip()
        )
    elif client:
        allowed_clients = frozenset({client})
    else:
        allowed_clients = frozenset()
    if (
        issuer != VISION_ISSUER
        or jwks != VISION_JWKS_URL
        or audience != VISION_AUDIENCE
        or not allowed_clients
        or not allowed_clients.issubset(VISION_READ_ALLOWED_CLIENTS)
        or (client and client not in allowed_clients)
    ):
        raise RuntimeError("Vision observation reader identity configuration rejected")
    return ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=allowed_clients,
        keys=JwksKeySource(jwks),
    )


def create_observation_query_app(
    reader: ObservationReader,
    verifier: VerifierLike,
) -> FastAPI:
    app = FastAPI(title="Vision Observation Read API", docs_url=None, redoc_url=None)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"status": "ok", "service": "vision-service", "contract": QUERY_CONTRACT}

    @app.get(
        "/internal/v1/worlds/{world_id}/runs/{simulation_run_id}/branches/{branch_id}/observations/{observation_id}",
        operation_id="visionInspectionObservationQueryV1",
    )
    def get_observation(  # pyright: ignore[reportUnusedFunction]
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
        observation_id: str,
        request: Request,
        serialized_component_id: str,
        serialized_component_revision: str,
        route_visit_id: str,
        maximum_age_seconds: int = Query(ge=1, le=MAX_READ_AGE_SECONDS),
    ) -> dict[str, object]:
        try:
            principal: ServicePrincipal = verifier.verify(
                bearer_token(request.headers.get("authorization"))
            )
            configured_clients = getattr(
                verifier, "_allowed", getattr(verifier, "allowed_clients", None)
            )
            allowed_clients = (
                frozenset(configured_clients)
                if configured_clients is not None
                else VISION_READ_ALLOWED_CLIENTS
            )
            if (
                principal.client_id not in allowed_clients
                or principal.client_id not in VISION_READ_ALLOWED_CLIENTS
                or principal.audience != VISION_AUDIENCE
            ):
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_exact_scopes(frozenset({VISION_READ_SCOPE}))
        except ServiceAuthError as error:
            status = 503 if error.code == "SIGNING_KEYS_UNAVAILABLE" else 401
            raise HTTPException(
                status_code=status,
                detail="authenticated Vision observation reader required",
                headers={"WWW-Authenticate": "Bearer"},
            ) from error
        binding = ObservationBinding(
            observation_id=observation_id,
            world_id=world_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            serialized_component_id=serialized_component_id,
            serialized_component_revision=serialized_component_revision,
            route_visit_id=route_visit_id,
            maximum_age_seconds=maximum_age_seconds,
        )
        try:
            return reader.read(binding)
        except ObservationQueryError as error:
            status = {
                "OBSERVATION_NOT_FOUND": 404,
                "OBSERVATION_STALE": 409,
                "OBSERVATION_STORE_UNAVAILABLE": 503,
            }.get(error.code, 422)
            if status == 503:
                raise HTTPException(
                    status_code=status, detail="Vision observation unavailable"
                ) from error
            raise HTTPException(
                status_code=status, detail="Vision observation query rejected"
            ) from error

    return app


def create_observation_query_app_from_env(
    environ: Mapping[str, str] = os.environ,
) -> FastAPI:
    dsn = environ.get("CAP_VISION_DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("CAP_VISION_DATABASE_URL is required")

    def db_connect() -> ConnectionLike:
        return cast(
            ConnectionLike,
            connect_runtime(dsn, application_name="vision-observation-query"),
        )

    return create_observation_query_app(
        ObservationReader(db_connect), observation_reader_verifier(environ)
    )
