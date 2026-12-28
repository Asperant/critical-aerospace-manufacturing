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
from cap_service_auth.actor_context import VerifiedActorContext
from jsonschema import Draft202012Validator, FormatChecker

from .clients import CoreOrderReadRequest, TwinSnapshotReadRequest
from .tool_registry import (
    ActorContext,
    ToolContext,
    ToolFailure,
    ToolResultStatus,
)
from .world_context_v1 import (
    SimulatorWorldContextError,
    SimulatorWorldContextRequestV1,
    parse_simulator_world_context_v1,
)

CORE_ORDER_QUERY_SCOPE = "core:order-query:read"
CORE_ORDER_QUERY_HTTP_CONTEXT = "bff.core-order-query-context.v1"
CORE_RCA_OPERATIONAL_CONTEXT_SCOPE = "core.rca-operational-context.read"
CORE_AUDIENCE = "manufacturing-core"
CORE_CLIENT_ID = "cap-ai-core-reader"
SIMULATOR_AUDIENCE = "manufacturing-simulator"
SIMULATOR_WORLD_CONTEXT_SCOPE = "simulator:world-context:read"
AI_SERVICE_IDENTITY = "cap-ai-intelligence"
_ORDER_SCHEMA = Path("services/manufacturing-core/contracts/v1/order-query.schema.json")
_RCA_OPERATIONAL_CONTEXT_REQUEST_SCHEMA = Path(
    "services/manufacturing-core/contracts/v1/rca-operational-context-request.v1.schema.json"
)
_RCA_OPERATIONAL_CONTEXT_RESULT_SCHEMA = Path(
    "services/manufacturing-core/contracts/v1/rca-operational-context-result.v1.schema.json"
)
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
        trace_headers: Callable[[], Mapping[str, str]] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url.startswith("http://") and not base_url.startswith("https://"):
            raise ValueError("Core base_url must be an absolute HTTP URL")
        self._base_url = base_url.rstrip("/")
        self._credentials = credentials
        self._trace_headers = trace_headers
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
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Correlation-ID": actor.correlation_id,
            "X-Cap-Context-Version": CORE_ORDER_QUERY_HTTP_CONTEXT,
            "X-Source-Timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "Cache-Control": "no-store",
        }
        if self._trace_headers is not None:
            headers.update(
                {
                    key: value
                    for key, value in self._trace_headers().items()
                    if isinstance(value, str) and value.strip()
                }
            )
        try:
            response = await self._client.get(
                url,
                headers=headers,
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


class CoreRcaOperationalContextTransportError(RuntimeError):
    """Fail-closed error from the authenticated Core RCA operational context query."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _rca_context_validators() -> tuple[Draft202012Validator, Draft202012Validator]:
    root = Path(__file__).resolve().parents[4]
    try:
        import json

        req_schema = json.loads(
            (root / _RCA_OPERATIONAL_CONTEXT_REQUEST_SCHEMA).read_text(encoding="utf-8")
        )
        res_schema = json.loads(
            (root / _RCA_OPERATIONAL_CONTEXT_RESULT_SCHEMA).read_text(encoding="utf-8")
        )
        return (
            Draft202012Validator(req_schema, format_checker=FormatChecker()),
            Draft202012Validator(res_schema, format_checker=FormatChecker()),
        )
    except (OSError, ValueError) as exc:
        raise CoreRcaOperationalContextTransportError(
            "CORE_RCA_CONTEXT_SCHEMA_UNAVAILABLE"
        ) from exc


class CoreRcaOperationalContextHttpClient:
    """Authenticated HTTP client for ``core.rca-operational-context.v1``."""

    def __init__(
        self,
        *,
        base_url: str,
        credentials: ScopedTokenIssuer,
        audience: str = CORE_AUDIENCE,
        expected_actor_audience: str = "ai-intelligence-service",
        endpoint_path: str = "/internal/v1/rca-operational-context/query",
        trace_headers: Callable[[], Mapping[str, str]] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("Core base_url must be an absolute HTTP URL")
        if not audience.strip():
            raise ValueError("Core token audience must be configured")
        if not expected_actor_audience.strip():
            raise ValueError("expected_actor_audience must be configured")
        if not endpoint_path.startswith("/"):
            raise ValueError("endpoint_path must start with '/'")
        self._base_url = base_url.rstrip("/")
        self._audience = audience
        self._expected_actor_audience = expected_actor_audience
        self._endpoint_path = endpoint_path
        self._credentials = credentials
        self._trace_headers = trace_headers
        self._client = http_client or httpx.AsyncClient(
            timeout=3.0, follow_redirects=False
        )
        self._owns_client = http_client is None
        self._req_schema, self._res_schema = _rca_context_validators()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def resolve(
        self, body: Mapping[str, Any], actor: VerifiedActorContext
    ) -> Mapping[str, Any]:
        """Resolve persisted Core associations bound to verified actor context."""
        if not isinstance(actor, VerifiedActorContext):
            raise CoreRcaOperationalContextTransportError(
                "TRUSTED_ACTOR_CONTEXT_REQUIRED"
            )
        if actor.audience != self._expected_actor_audience:
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_DENIED")
        raw_input = body.get("input_context")
        if not isinstance(raw_input, Mapping):
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_REQUEST_INVALID"
            )
        request_payload = {
            "contract_version": "core.rca-operational-context.v1",
            "incident_id": raw_input.get("incident_id"),
            "world_id": actor.world_id,
            "simulation_run_id": actor.run_id,
            "branch_id": actor.branch_id,
            "base_revision": raw_input.get("base_revision"),
        }
        if list(self._req_schema.iter_errors(request_payload)):
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_REQUEST_INVALID"
            )
        try:
            token = await self._credentials.access_token(
                audience=self._audience,
                scope=CORE_RCA_OPERATIONAL_CONTEXT_SCOPE,
            )
        except Exception as exc:
            raise CoreRcaOperationalContextTransportError(
                "SERVICE_TOKEN_UNAVAILABLE"
            ) from exc
        if not isinstance(token, str) or not token.strip():
            raise CoreRcaOperationalContextTransportError("SERVICE_TOKEN_UNAVAILABLE")

        headers = {
            "Authorization": f"Bearer {token}",
            "X-Correlation-ID": actor.correlation_id,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
        }
        if self._trace_headers is not None:
            try:
                headers.update(dict(self._trace_headers()))
            except Exception as exc:
                raise CoreRcaOperationalContextTransportError(
                    "CORE_RCA_CONTEXT_TRACE_UNAVAILABLE"
                ) from exc

        url = f"{self._base_url}{self._endpoint_path}"
        try:
            response = await self._client.post(
                url, json=request_payload, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_TIMEOUT"
            ) from exc
        except httpx.HTTPError as exc:
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_UNAVAILABLE"
            ) from exc

        if response.status_code in {401, 403}:
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_DENIED")
        if response.status_code != 200:
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_UNAVAILABLE"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_RESPONSE_INVALID"
            ) from exc
        if not isinstance(payload, Mapping) or list(
            self._res_schema.iter_errors(payload)
        ):
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_RESPONSE_INVALID"
            )

        status = payload["status"]
        if status == "NOT_FOUND":
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_NOT_FOUND")
        if status == "AMBIGUOUS":
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_AMBIGUOUS")
        if status == "STALE":
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_STALE")
        if status == "CONTEXT_MISMATCH":
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_MISMATCH")
        if status != "FOUND":
            raise CoreRcaOperationalContextTransportError(
                "CORE_RCA_CONTEXT_RESPONSE_INVALID"
            )

        for field in (
            "incident_id",
            "world_id",
            "simulation_run_id",
            "branch_id",
            "base_revision",
        ):
            if payload.get(field) != request_payload[field]:
                raise CoreRcaOperationalContextTransportError(
                    "CORE_RCA_CONTEXT_MISMATCH"
                )

        associations = payload["associations"]
        if not associations:
            raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_NOT_FOUND")
        for assoc in associations:
            if (
                assoc["component_revision"] != assoc["current_component_revision"]
                or assoc["lot_revision"] != assoc["current_lot_revision"]
                or assoc["order_revision"] != assoc["current_order_revision"]
            ):
                raise CoreRcaOperationalContextTransportError("CORE_RCA_CONTEXT_STALE")

        return {
            "incident_id": payload["incident_id"],
            "base_revision": payload["base_revision"],
            "world_id": payload["world_id"],
            "simulation_run_id": payload["simulation_run_id"],
            "branch_id": payload["branch_id"],
            "producer_id": payload.get("producer_id"),
            "source_event_id": payload.get("source_event_id"),
            "source_revision": payload.get("source_revision"),
            "associations": [dict(item) for item in associations],
            "order_ids": tuple(
                dict.fromkeys(item["order_id"] for item in associations)
            ),
            "lot_ids": tuple(dict.fromkeys(item["lot_id"] for item in associations)),
            "component_ids": tuple(
                dict.fromkeys(item["component_id"] for item in associations)
            ),
        }


class SyncTokenIssuer(Protocol):
    def token(self) -> str: ...


class SimulatorWorldContextHttpClient:
    """Authenticated HTTP client for ``simulator.world-context.v1``."""

    def __init__(
        self,
        *,
        base_url: str,
        credentials: SyncTokenIssuer,
        timeout_seconds: float = 5.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._credentials = credentials
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __call__(self, request: SimulatorWorldContextRequestV1) -> Mapping[str, object]:
        try:
            token = self._credentials.token()
        except Exception as exc:
            raise SimulatorWorldContextError("SIMULATOR_TOKEN_UNAVAILABLE") from exc
        if not isinstance(token, str) or not token.strip():
            raise SimulatorWorldContextError("SIMULATOR_TOKEN_UNAVAILABLE")

        payload = {
            "world_id": request.world_id,
            "simulation_run_id": request.simulation_run_id,
            "branch_id": request.branch_id,
        }
        try:
            response = self._client.post(
                f"{self._base_url}/internal/v1/worlds/context/query",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TimeoutException as exc:
            raise SimulatorWorldContextError("SIMULATOR_WORLD_CONTEXT_TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise SimulatorWorldContextError(
                "SIMULATOR_WORLD_CONTEXT_UNAVAILABLE"
            ) from exc

        if response.status_code in {401, 403}:
            raise SimulatorWorldContextError("SIMULATOR_WORLD_CONTEXT_DENIED")
        if response.status_code == 404:
            raise SimulatorWorldContextError("WORLD_CONTEXT_NOT_FOUND")
        if response.status_code == 409:
            raise SimulatorWorldContextError("WORLD_CONTEXT_BINDING_MISMATCH")
        if response.status_code != 200:
            raise SimulatorWorldContextError("SIMULATOR_WORLD_CONTEXT_UNAVAILABLE")

        try:
            body = response.json()
        except ValueError as exc:
            raise SimulatorWorldContextError("WORLD_CONTEXT_SCHEMA_MISMATCH") from exc
        if not isinstance(body, Mapping):
            raise SimulatorWorldContextError("WORLD_CONTEXT_SCHEMA_MISMATCH")
        # Validate schema and invariants fail-closed before returning mapping.
        parse_simulator_world_context_v1(body)
        return body
