"""Authenticated HTTP adapters for the AI tool ports.

The transport receives only service credentials supplied by composition. It
never accepts bearer material, identity, scope, or WorldID from model output.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from jsonschema import Draft202012Validator, FormatChecker

from .clients import CoreOrderReadRequest, TwinSnapshotReadRequest
from .tool_registry import (
    ActorContext,
    ToolContext,
    ToolFailure,
    ToolResultStatus,
)

CORE_ORDER_QUERY_SCOPE = "core:order-query:read"
CORE_AUDIENCE = "manufacturing-core"
CORE_CLIENT_ID = "cap-ai-core-reader"
AI_SERVICE_IDENTITY = "cap-ai-intelligence"
_ORDER_SCHEMA = Path("services/manufacturing-core/contracts/v1/order-query.schema.json")
TWIN_SCHEDULING_SNAPSHOT_SCOPE = "twin:scheduling-snapshot:read"
TWIN_CLIENT_ID = "cap-ai-intelligence"
_TWIN_SNAPSHOT_SCHEMA = Path(
    "services/manufacturing-core/contracts/v1/scheduling-snapshot.v1.schema.json"
)
VISION_OBSERVATION_QUERY_SCOPE = "vision:inspection-observation:read"
VISION_AUDIENCE = "vision-service"
VISION_OBSERVATION_QUERY_SCHEMA = Path(
    "services/vision-service/contracts/v1/inspection-observation-query.v1.schema.json"
)


class ScopedTokenIssuer(Protocol):
    async def access_token(self, *, audience: str, scope: str) -> str: ...


class CoreOrderQueryTransportError(ToolFailure):
    """A trusted Core query failed closed with a stable, non-echoing code."""

    def __init__(self, code: str) -> None:
        self.code = code
        if code in {"CORE_ORDER_QUERY_DENIED", "AI_SERVICE_IDENTITY_MISMATCH"}:
            status = ToolResultStatus.UNAUTHORIZED
        elif code == "CORE_ORDER_QUERY_TIMEOUT":
            status = ToolResultStatus.TIMEOUT
        elif code in {
            "ORDER_NOT_FOUND",
            "CORE_ORDER_QUERY_UNAVAILABLE",
            "SERVICE_TOKEN_UNAVAILABLE",
        }:
            status = ToolResultStatus.DEPENDENCY_UNAVAILABLE
        elif code == "TRUSTED_ACTOR_CONTEXT_REQUIRED":
            status = ToolResultStatus.UNAUTHORIZED
        else:
            status = ToolResultStatus.FAILED
        super().__init__(status, code)


def _actor(context: ToolContext) -> ActorContext:
    actor = context.actor_context
    if not isinstance(actor, ActorContext):
        raise CoreOrderQueryTransportError("TRUSTED_ACTOR_CONTEXT_REQUIRED")
    if actor.service_identity != AI_SERVICE_IDENTITY:
        raise CoreOrderQueryTransportError("AI_SERVICE_IDENTITY_MISMATCH")
    return actor


def _validator() -> Draft202012Validator:
    root = Path(__file__).resolve().parents[4]
    schema = root / _ORDER_SCHEMA
    try:
        import json

        return Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise CoreOrderQueryTransportError("CORE_ORDER_SCHEMA_UNAVAILABLE") from exc


def _twin_validator() -> Draft202012Validator:
    root = Path(__file__).resolve().parents[4]
    schema = root / _TWIN_SNAPSHOT_SCHEMA
    try:
        import json

        return Draft202012Validator(
            json.loads(schema.read_text(encoding="utf-8")),
            format_checker=FormatChecker(),
        )
    except (OSError, ValueError) as exc:
        raise TwinSchedulingSnapshotTransportError(
            "TWIN_SNAPSHOT_SCHEMA_UNAVAILABLE"
        ) from exc


def _vision_observation_query_validator() -> Draft202012Validator:
    root = Path(__file__).resolve().parents[4]
    schema = root / VISION_OBSERVATION_QUERY_SCHEMA
    try:
        import json

        return Draft202012Validator(
            json.loads(schema.read_text(encoding="utf-8")),
            format_checker=FormatChecker(),
        )
    except (OSError, ValueError) as exc:
        raise VisionObservationQueryTransportError(
            "VISION_OBSERVATION_SCHEMA_UNAVAILABLE"
        ) from exc


class TwinSchedulingSnapshotTransportError(ToolFailure):
    """A trusted Twin snapshot read failed closed with a stable error code."""

    def __init__(self, code: str) -> None:
        self.code = code
        if code in {"TWIN_SNAPSHOT_DENIED", "AI_SERVICE_IDENTITY_MISMATCH"}:
            status = ToolResultStatus.UNAUTHORIZED
        elif code == "TWIN_SNAPSHOT_TIMEOUT":
            status = ToolResultStatus.TIMEOUT
        elif code == "TWIN_SNAPSHOT_STALE":
            status = ToolResultStatus.STALE
        elif code in {
            "TWIN_SNAPSHOT_UNAVAILABLE",
            "SERVICE_TOKEN_UNAVAILABLE",
        }:
            status = ToolResultStatus.DEPENDENCY_UNAVAILABLE
        elif code == "TRUSTED_ACTOR_CONTEXT_REQUIRED":
            status = ToolResultStatus.UNAUTHORIZED
        else:
            status = ToolResultStatus.FAILED
        super().__init__(status, code)


def _aware_utc(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        return None
    return parsed.astimezone(UTC)


class TwinSchedulingSnapshotHttpClient:
    """Read one exact, authenticated, fresh Twin SchedulingSnapshot revision."""

    def __init__(
        self,
        *,
        base_url: str,
        audience: str,
        credentials: ScopedTokenIssuer,
        trace_headers: Callable[[], Mapping[str, str]],
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("Twin base_url must be an absolute HTTP URL")
        if not audience.strip():
            raise ValueError("Twin token audience must be configured")
        self._base_url = base_url.rstrip("/")
        self._audience = audience
        self._credentials = credentials
        self._client = http_client or httpx.AsyncClient(timeout=3.0)
        self._owns_client = http_client is None
        self._trace_headers = trace_headers
        self._schema = _twin_validator()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def read_snapshot(
        self, request: TwinSnapshotReadRequest, context: ToolContext
    ) -> Mapping[str, Any]:
        actor = context.actor_context
        if not isinstance(actor, ActorContext):
            raise TwinSchedulingSnapshotTransportError("TRUSTED_ACTOR_CONTEXT_REQUIRED")
        if actor.service_identity != TWIN_CLIENT_ID:
            raise TwinSchedulingSnapshotTransportError("AI_SERVICE_IDENTITY_MISMATCH")
        try:
            propagated = dict(self._trace_headers())
        except Exception as exc:
            raise TwinSchedulingSnapshotTransportError(
                "TWIN_TRACE_CONTEXT_UNAVAILABLE"
            ) from exc
        traceparent = propagated.get("traceparent") or propagated.get("Traceparent")
        if not isinstance(traceparent, str) or not traceparent.strip():
            raise TwinSchedulingSnapshotTransportError("TWIN_TRACE_CONTEXT_REQUIRED")
        try:
            token = await self._credentials.access_token(
                audience=self._audience, scope=TWIN_SCHEDULING_SNAPSHOT_SCOPE
            )
        except Exception as exc:
            raise TwinSchedulingSnapshotTransportError(
                "SERVICE_TOKEN_UNAVAILABLE"
            ) from exc
        if not isinstance(token, str) or not token.strip():
            raise TwinSchedulingSnapshotTransportError("SERVICE_TOKEN_UNAVAILABLE")
        url = (
            f"{self._base_url}/internal/v1/scheduling-snapshots/"
            f"{quote(context.world_id, safe='')}"
        )
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Correlation-ID": actor.correlation_id,
            "Accept": "application/json",
            "Cache-Control": "no-store",
        }
        headers.update(propagated)
        try:
            response = await self._client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            raise TwinSchedulingSnapshotTransportError("TWIN_SNAPSHOT_TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise TwinSchedulingSnapshotTransportError(
                "TWIN_SNAPSHOT_UNAVAILABLE"
            ) from exc
        if response.status_code in {401, 403}:
            raise TwinSchedulingSnapshotTransportError("TWIN_SNAPSHOT_DENIED")
        if response.status_code != 200:
            raise TwinSchedulingSnapshotTransportError("TWIN_SNAPSHOT_UNAVAILABLE")
        try:
            payload = response.json()
        except ValueError as exc:
            raise TwinSchedulingSnapshotTransportError(
                "TWIN_SNAPSHOT_RESPONSE_INVALID"
            ) from exc
        if not isinstance(payload, Mapping) or list(self._schema.iter_errors(payload)):
            raise TwinSchedulingSnapshotTransportError("TWIN_SNAPSHOT_RESPONSE_INVALID")
        if payload["world_id"] != context.world_id:
            raise TwinSchedulingSnapshotTransportError("TWIN_SNAPSHOT_WORLD_MISMATCH")
        if payload["snapshot_revision"] != request.snapshot_revision:
            raise TwinSchedulingSnapshotTransportError(
                "TWIN_SNAPSHOT_REVISION_MISMATCH"
            )
        freshness = payload["freshness"]
        valid_until = _aware_utc(freshness["valid_until"])
        generated_at = _aware_utc(payload["generated_at"])
        if (
            freshness["status"] != "FRESH"
            or generated_at is None
            or valid_until is None
            or valid_until <= generated_at
            or valid_until <= datetime.now(UTC)
        ):
            raise TwinSchedulingSnapshotTransportError("TWIN_SNAPSHOT_STALE")
        return payload


class CoreOrderQueryHttpClient:
    """Call Core's exact, authenticated v1 order closure query."""

    def __init__(
        self,
        *,
        base_url: str,
        credentials: ScopedTokenIssuer,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url.startswith("http://") and not base_url.startswith("https://"):
            raise ValueError("Core base_url must be an absolute HTTP URL")
        self._base_url = base_url.rstrip("/")
        self._credentials = credentials
        self._client = http_client or httpx.AsyncClient(timeout=3.0)
        self._owns_client = http_client is None
        self._schema = _validator()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def read_order(
        self, request: CoreOrderReadRequest, context: ToolContext
    ) -> Mapping[str, Any]:
        actor = _actor(context)
        try:
            token = await self._credentials.access_token(
                audience=CORE_AUDIENCE, scope=CORE_ORDER_QUERY_SCOPE
            )
        except Exception as exc:
            raise CoreOrderQueryTransportError("SERVICE_TOKEN_UNAVAILABLE") from exc
        if not isinstance(token, str) or not token.strip():
            raise CoreOrderQueryTransportError("SERVICE_TOKEN_UNAVAILABLE")
        url = (
            f"{self._base_url}/internal/v1/worlds/{quote(context.world_id, safe='')}"
            f"/orders/{quote(request.order_id, safe='')}"
        )
        try:
            response = await self._client.get(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Correlation-ID": actor.correlation_id,
                    "Cache-Control": "no-store",
                },
            )
        except httpx.TimeoutException as exc:
            raise CoreOrderQueryTransportError("CORE_ORDER_QUERY_TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise CoreOrderQueryTransportError("CORE_ORDER_QUERY_UNAVAILABLE") from exc
        if response.status_code == 404:
            raise CoreOrderQueryTransportError("ORDER_NOT_FOUND")
        if response.status_code in {401, 403}:
            raise CoreOrderQueryTransportError("CORE_ORDER_QUERY_DENIED")
        if response.status_code != 200:
            raise CoreOrderQueryTransportError("CORE_ORDER_QUERY_UNAVAILABLE")
        try:
            payload = response.json()
        except ValueError as exc:
            raise CoreOrderQueryTransportError("CORE_ORDER_RESPONSE_INVALID") from exc
        if not isinstance(payload, Mapping) or list(self._schema.iter_errors(payload)):
            raise CoreOrderQueryTransportError("CORE_ORDER_RESPONSE_INVALID")
        if payload["order"]["id"] != request.order_id:
            raise CoreOrderQueryTransportError("CORE_ORDER_IDENTITY_MISMATCH")
        return payload


@dataclass(frozen=True, slots=True)
class M3VisionRouteVisitBinding:
    """Canonical route visit facts required to join Vision evidence to M3."""

    world_id: str
    simulation_run_id: str
    branch_id: str
    observation_id: str
    lot_id: str
    lot_revision: str
    serialized_component_id: str
    serialized_component_revision: str
    route_visit_id: str
    operation_id: str
    operation_revision: str
    simulation_tick: int

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (
                self.world_id,
                self.simulation_run_id,
                self.branch_id,
                self.observation_id,
                self.lot_id,
                self.lot_revision,
                self.serialized_component_id,
                self.serialized_component_revision,
                self.route_visit_id,
                self.operation_id,
                self.operation_revision,
            )
        ):
            raise ValueError("M3 route visit binding fields must be non-empty")
        if isinstance(self.simulation_tick, bool) or self.simulation_tick < 0:
            raise ValueError("M3 route visit simulation_tick must be non-negative")


class VisionObservationQueryTransportError(ToolFailure):
    """An authenticated Vision read failed or did not match canonical lineage."""

    def __init__(self, code: str) -> None:
        self.code = code
        if code in {
            "VISION_OBSERVATION_QUERY_DENIED",
            "TRUSTED_ACTOR_CONTEXT_REQUIRED",
            "AI_SERVICE_IDENTITY_MISMATCH",
        }:
            status = ToolResultStatus.UNAUTHORIZED
        elif code == "VISION_OBSERVATION_QUERY_TIMEOUT":
            status = ToolResultStatus.TIMEOUT
        elif code in {
            "SERVICE_TOKEN_UNAVAILABLE",
            "VISION_OBSERVATION_QUERY_UNAVAILABLE",
        }:
            status = ToolResultStatus.DEPENDENCY_UNAVAILABLE
        else:
            status = ToolResultStatus.FAILED
        super().__init__(status, code)


class VisionObservationQueryHttpClient:
    """Read exact immutable Vision evidence for an independently bound M3 visit.

    The returned object remains perception evidence. Canonical operation identity
    and Simulator tick come from the caller's verified route-visit facts and are
    carried alongside the response; Vision predictions are never converted to M3
    labels or feature values here.
    """

    def __init__(
        self,
        *,
        base_url: str,
        credentials: ScopedTokenIssuer,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("Vision base_url must be an absolute HTTP URL")
        self._base_url = base_url.rstrip("/")
        self._credentials = credentials
        self._client = http_client or httpx.AsyncClient(timeout=3.0)
        self._owns_client = http_client is None
        self._schema = _vision_observation_query_validator()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def read_observation(
        self,
        binding: M3VisionRouteVisitBinding,
        context: ToolContext,
    ) -> Mapping[str, Any]:
        actor = context.actor_context
        if not isinstance(actor, ActorContext):
            raise VisionObservationQueryTransportError("TRUSTED_ACTOR_CONTEXT_REQUIRED")
        if actor.service_identity != AI_SERVICE_IDENTITY:
            raise VisionObservationQueryTransportError("AI_SERVICE_IDENTITY_MISMATCH")
        if context.world_id != binding.world_id:
            raise VisionObservationQueryTransportError("VISION_WORLD_MISMATCH")
        try:
            token = await self._credentials.access_token(
                audience=VISION_AUDIENCE, scope=VISION_OBSERVATION_QUERY_SCOPE
            )
        except Exception as exc:
            raise VisionObservationQueryTransportError(
                "SERVICE_TOKEN_UNAVAILABLE"
            ) from exc
        if not isinstance(token, str) or not token.strip():
            raise VisionObservationQueryTransportError("SERVICE_TOKEN_UNAVAILABLE")
        url = (
            f"{self._base_url}/internal/v1/worlds/{quote(binding.world_id, safe='')}"
            f"/runs/{quote(binding.simulation_run_id, safe='')}"
            f"/branches/{quote(binding.branch_id, safe='')}"
            f"/observations/{quote(binding.observation_id, safe='')}"
        )
        try:
            response = await self._client.get(
                url,
                params={
                    "serialized_component_id": binding.serialized_component_id,
                    "serialized_component_revision": binding.serialized_component_revision,
                    "route_visit_id": binding.route_visit_id,
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Correlation-ID": actor.correlation_id,
                    "Accept": "application/json",
                    "Cache-Control": "no-store",
                },
            )
        except httpx.TimeoutException as exc:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_QUERY_TIMEOUT"
            ) from exc
        except httpx.HTTPError as exc:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_QUERY_UNAVAILABLE"
            ) from exc
        if response.status_code in {401, 403}:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_QUERY_DENIED"
            )
        if response.status_code != 200:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_QUERY_UNAVAILABLE"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_RESPONSE_INVALID"
            ) from exc
        if not isinstance(payload, Mapping) or list(self._schema.iter_errors(payload)):
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_RESPONSE_INVALID"
            )
        expected = {
            "world_id": binding.world_id,
            "simulation_run_id": binding.simulation_run_id,
            "branch_id": binding.branch_id,
            "observation_id": binding.observation_id,
            "serialized_component_id": binding.serialized_component_id,
            "serialized_component_revision": binding.serialized_component_revision,
            "route_visit_id": binding.route_visit_id,
        }
        actual = {key: payload[key] for key in expected}
        if actual != expected:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_BINDING_MISMATCH"
            )
        observation = payload["observation"]
        if not isinstance(observation, Mapping):
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_RESPONSE_INVALID"
            )
        subject = observation["subject"]
        observed_context = observation["context"]
        embedded = {
            "world_id": observed_context["world_id"],
            "simulation_run_id": observed_context["simulation_run_id"],
            "branch_id": observed_context["branch_id"],
            "observation_id": observation["observation_id"],
            "lot_id": subject["lot_id"],
            "lot_revision": subject["lot_revision"],
            "serialized_component_id": subject["serialized_component_id"],
            "serialized_component_revision": subject["serialized_component_revision"],
            "route_visit_id": subject["route_visit_id"],
        }
        expected_embedded = {
            **expected,
            "lot_id": binding.lot_id,
            "lot_revision": binding.lot_revision,
        }
        if embedded != expected_embedded:
            raise VisionObservationQueryTransportError(
                "VISION_OBSERVATION_BINDING_MISMATCH"
            )
        result = dict(payload)
        result["canonical_route_visit"] = {
            "operation_id": binding.operation_id,
            "operation_revision": binding.operation_revision,
            "simulation_tick": binding.simulation_tick,
        }
        return result


TokenProviderFactory = Callable[[str, str], Awaitable[str]]
