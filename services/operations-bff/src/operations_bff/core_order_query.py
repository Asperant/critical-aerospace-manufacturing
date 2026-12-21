"""Authenticated transport for the existing read-only Core Order Query v1."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol, cast
from urllib.parse import quote

import httpx
from opentelemetry import propagate, trace

from .backend_context import (
    CORE_ORDER_QUERY_HTTP_CONTEXT,
    BackendContextError,
    BoundCoreOrderQueryV1,
    RequestTimeContext,
)

CORE_AUDIENCE = "manufacturing-core"
CORE_ORDER_QUERY_SCOPE = "core:order-query:read"
CORE_ORDER_QUERY_CLIENT_ID = "cap-operations-bff"


class CoreOrderQueryTransportError(RuntimeError):
    """Stable failure that does not expose tokens or backend response bodies."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ServiceTokenProvider(Protocol):
    def token(self) -> str: ...


def _source_timestamp(value: RequestTimeContext) -> str:
    if not isinstance(value, datetime) or value.utcoffset() != UTC.utcoffset(value):
        raise CoreOrderQueryTransportError("UTC_SOURCE_TIMESTAMP_REQUIRED")
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class CoreOrderQueryResponse:
    payload: dict[str, Any]
    source_timestamp: datetime
    core_processed_at: datetime
    traceparent: str


class CoreOrderQueryHTTPClient:
    """Call the Core route with exact service credentials and typed metadata."""

    def __init__(
        self,
        *,
        base_url: str,
        token_provider: ServiceTokenProvider,
        client: httpx.Client,
    ) -> None:
        if not base_url.startswith("http://") and not base_url.startswith("https://"):
            raise ValueError("Core base URL must be absolute HTTP(S)")
        self._base_url = base_url.rstrip("/")
        self._tokens = token_provider
        self._client = client

    def query(self, bound: BoundCoreOrderQueryV1[Any]) -> CoreOrderQueryResponse:
        if bound.operation_id != "core.order-query" or bound.operation_version != 1:
            raise CoreOrderQueryTransportError("OPERATION_VERSION_MISMATCH")
        metadata = bound.context.metadata
        if metadata.traceparent is None:
            raise CoreOrderQueryTransportError("TRACE_CONTEXT_REQUIRED")
        try:
            source_timestamp = _source_timestamp(metadata.time_context)
        except (BackendContextError, ValueError) as exc:
            raise CoreOrderQueryTransportError("REQUEST_CONTEXT_INVALID") from exc
        try:
            token = self._tokens.token()
        except Exception as exc:
            raise CoreOrderQueryTransportError("SERVICE_TOKEN_UNAVAILABLE") from exc

        headers = {
            "Authorization": f"Bearer {token}",
            "X-CAP-Context-Version": CORE_ORDER_QUERY_HTTP_CONTEXT,
            "X-Correlation-ID": metadata.correlation_id,
            "traceparent": metadata.traceparent,
            "X-Source-Timestamp": source_timestamp,
        }
        if metadata.causation_id is not None:
            headers["X-Causation-ID"] = metadata.causation_id
        url = (
            f"{self._base_url}/internal/v1/worlds/"
            f"{quote(metadata.world_id, safe='')}/orders/"
            f"{quote(bound.request.order_id, safe='')}"
        )
        try:
            response = self._client.get(url, headers=headers, timeout=5.0)
        except httpx.HTTPError as exc:
            raise CoreOrderQueryTransportError("CORE_UNAVAILABLE") from exc
        if response.status_code in (401, 403):
            raise CoreOrderQueryTransportError("CORE_AUTHORIZATION_REJECTED")
        if response.status_code == 409:
            raise CoreOrderQueryTransportError("CORE_WORLD_REJECTED")
        if response.status_code >= 400:
            raise CoreOrderQueryTransportError("CORE_QUERY_FAILED")
        try:
            payload = response.json()
            processed_raw = response.headers["X-Core-Processed-At"]
            processed_at = datetime.fromisoformat(processed_raw.replace("Z", "+00:00"))
        except (ValueError, KeyError, TypeError) as exc:
            raise CoreOrderQueryTransportError("CORE_RESPONSE_INVALID") from exc
        if (
            not isinstance(payload, dict)
            or processed_at.tzinfo is None
            or processed_at.utcoffset() != UTC.utcoffset(processed_at)
        ):
            raise CoreOrderQueryTransportError("CORE_RESPONSE_INVALID")
        request_context = payload.get("request_context")
        if not isinstance(request_context, dict):
            raise CoreOrderQueryTransportError("CORE_RESPONSE_CONTEXT_INVALID")
        try:
            returned_source = datetime.fromisoformat(
                str(request_context["source_timestamp"]).replace("Z", "+00:00")
            )
            returned_processed = datetime.fromisoformat(
                str(request_context["core_processed_at"]).replace("Z", "+00:00")
            )
            response_context_valid = (
                request_context.get("context_version") == CORE_ORDER_QUERY_HTTP_CONTEXT
                and request_context.get("world_id") == metadata.world_id
                and request_context.get("correlation_id") == metadata.correlation_id
                and request_context.get("causation_id") == metadata.causation_id
                and request_context.get("trace_id") == metadata.trace_id
                and request_context.get("traceparent") == metadata.traceparent
                and returned_source.tzinfo is not None
                and returned_source.utcoffset() == UTC.utcoffset(returned_source)
                and returned_processed.tzinfo is not None
                and returned_processed.utcoffset() == UTC.utcoffset(returned_processed)
                and returned_source
                == datetime.fromisoformat(source_timestamp.replace("Z", "+00:00"))
                and returned_processed == processed_at
                and returned_processed >= returned_source
            )
        except (KeyError, TypeError, ValueError):
            response_context_valid = False
        if not response_context_valid:
            raise CoreOrderQueryTransportError("CORE_RESPONSE_CONTEXT_INVALID")
        return CoreOrderQueryResponse(
            payload=cast(dict[str, Any], payload),
            source_timestamp=datetime.fromisoformat(
                source_timestamp.replace("Z", "+00:00")
            ),
            core_processed_at=processed_at,
            traceparent=metadata.traceparent,
        )


def child_traceparent() -> str:
    """Create a child span and return its W3C propagation value."""
    tracer = trace.get_tracer("operations-bff.core-order-query")
    with tracer.start_as_current_span("core.order-query"):
        carrier: dict[str, str] = {}
        propagate.inject(carrier)
    value = carrier.get("traceparent")
    if not value:
        raise CoreOrderQueryTransportError("TRACE_PROVIDER_UNAVAILABLE")
    return value
