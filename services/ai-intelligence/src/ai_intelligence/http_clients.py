"""Authenticated HTTP adapters for the AI tool ports.

The transport receives only service credentials supplied by composition. It
never accepts bearer material, identity, scope, or WorldID from model output.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from jsonschema import Draft202012Validator

from .clients import CoreOrderReadRequest
from .tool_registry import (
    ActorContext,
    ToolContext,
    ToolFailure,
    ToolResultStatus,
)

CORE_ORDER_QUERY_SCOPE = "core:order-query:read"
CORE_AUDIENCE = "manufacturing-core"
CORE_CLIENT_ID = "cap-ai-intelligence"
_ORDER_SCHEMA = Path("services/manufacturing-core/contracts/v1/order-query.schema.json")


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
    if actor.service_identity != CORE_CLIENT_ID:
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


TokenProviderFactory = Callable[[str, str], Awaitable[str]]
