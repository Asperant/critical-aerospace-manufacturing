"""Explicit OpenAI-compatible HTTP transport for the provider-neutral gateway.

This adapter has no endpoint, model, or credential defaults. It accepts only an
already audited :class:`AuthorizedProviderRequest`; payload policy and provider
selection remain the responsibility of application composition.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

import httpx

from .behavior import ProviderIdentity, ProviderMode
from .provider import (
    AuthorizedProviderRequest,
    ProviderResponse,
    ProviderUsage,
)


class SecretValueSource(Protocol):
    """Return the current deployment secret without exposing it in repr/logs."""

    def __call__(self) -> str | None: ...


class UsageCostSource(Protocol):
    """Apply the deployment's explicit price policy to reported token counts."""

    def __call__(self, input_tokens: int, output_tokens: int) -> Decimal: ...


class HttpProviderError(RuntimeError):
    """Stable provider transport failure that never includes response content."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class HttpQuotaExceededError(HttpProviderError):
    """Provider HTTP 429 rate-limit/quota failure with sanitized retry metadata."""

    def __init__(
        self,
        code: str = "PROVIDER_RATE_LIMITED",
        *,
        retry_after_seconds: float | None = None,
        rate_limit_remaining: int | None = None,
        rate_limit_reset_seconds: float | None = None,
    ) -> None:
        self.retry_after_seconds = retry_after_seconds
        self.rate_limit_remaining = rate_limit_remaining
        self.rate_limit_reset_seconds = rate_limit_reset_seconds
        super().__init__(code)


class HttpTransientProviderError(HttpProviderError):
    """Transient upstream provider error (5xx / timeout / transport) safe to retry."""

    transient: bool = True

    def __init__(
        self,
        code: str = "PROVIDER_HTTP_FAILURE",
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(code)


def _parse_duration_seconds(raw: str | None) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    try:
        val = float(text)
        return val if val >= 0 else None
    except ValueError:
        pass
    total = 0.0
    num = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isdigit() or ch == ".":
            num += ch
            i += 1
            continue
        if not num:
            return None
        val = float(num)
        num = ""
        if text.startswith("ms", i):
            total += val / 1000.0
            i += 2
        elif ch == "h":
            total += val * 3600.0
            i += 1
        elif ch == "m":
            total += val * 60.0
            i += 1
        elif ch == "s":
            total += val
            i += 1
        else:
            return None
    if num:
        total += float(num)
    return total if total >= 0 else None


def _parse_rate_limit_headers(
    headers: httpx.Headers,
) -> tuple[float | None, int | None, float | None]:
    retry_after = _parse_duration_seconds(headers.get("retry-after"))
    reset_tokens = _parse_duration_seconds(headers.get("x-ratelimit-reset-tokens"))
    reset_requests = _parse_duration_seconds(headers.get("x-ratelimit-reset-requests"))
    reset_candidates = [v for v in (reset_tokens, reset_requests) if v is not None]
    reset_seconds = max(reset_candidates) if reset_candidates else None
    remaining: int | None = None
    for key in ("x-ratelimit-remaining-tokens", "x-ratelimit-remaining-requests"):
        raw_rem = headers.get(key)
        if raw_rem is not None:
            try:
                parsed = int(raw_rem.strip())
                remaining = parsed if remaining is None else min(remaining, parsed)
            except ValueError:
                pass
    effective_retry = retry_after if retry_after is not None else reset_seconds
    return effective_retry, remaining, reset_seconds


@dataclass(frozen=True, slots=True)
class OpenAICompatibleHttpProvider:
    """Transport to an explicitly configured Chat Completions compatible API.

    ``endpoint`` must be the complete ``/chat/completions`` URL. The audited
    JSON payload is sent byte-for-byte as the request body. A caller may supply
    a secret source; an empty source means unauthenticated local transport.
    Redirects are disabled so bearer credentials cannot be forwarded elsewhere.
    """

    identity: ProviderIdentity = field()
    endpoint: str
    usage_cost: UsageCostSource
    secret_source: SecretValueSource | None = field(default=None, repr=False)
    require_system_fingerprint: bool = False
    separate_runtime_fingerprint: bool = False
    _client: httpx.AsyncClient | None = field(default=None, repr=False, compare=False)
    _owns_client: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.identity, ProviderIdentity):
            raise ValueError("provider identity is required")
        if not callable(self.usage_cost):
            raise ValueError("explicit provider usage cost policy is required")
        if self.identity.mode not in {ProviderMode.LOCAL, ProviderMode.REMOTE}:
            raise ValueError("HTTP provider must be LOCAL or REMOTE")
        parsed = httpx.URL(self.endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.host
            or not parsed.path.rstrip("/").endswith("/chat/completions")
            or bool(parsed.username)
            or bool(parsed.password)
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("explicit Chat Completions endpoint is required")
        if self.identity.mode is ProviderMode.REMOTE and parsed.scheme != "https":
            raise ValueError("remote provider transport requires HTTPS")
        if self._client is None:
            object.__setattr__(
                self,
                "_client",
                httpx.AsyncClient(timeout=30.0, follow_redirects=False),
            )
            object.__setattr__(self, "_owns_client", True)

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()

    async def complete(self, request: AuthorizedProviderRequest) -> ProviderResponse:
        if not isinstance(request, AuthorizedProviderRequest):
            raise HttpProviderError("PROVIDER_REQUEST_INVALID")
        try:
            payload = json.loads(request.payload_json)
        except (TypeError, ValueError):
            raise HttpProviderError("PROVIDER_REQUEST_INVALID") from None
        if not isinstance(payload, Mapping):
            raise HttpProviderError("PROVIDER_REQUEST_INVALID")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Agent-Run-ID": request.agent_run_id,
            "X-Behavior-Bundle-Version": request.behavior_bundle_version,
        }
        if self.secret_source is not None:
            try:
                token = self.secret_source()
            except Exception:
                raise HttpProviderError("PROVIDER_CREDENTIAL_UNAVAILABLE") from None
            if token is not None:
                if not isinstance(token, str) or not token.strip() or "\n" in token:
                    raise HttpProviderError("PROVIDER_CREDENTIAL_UNAVAILABLE")
                headers["Authorization"] = f"Bearer {token}"
        client = self._client
        if client is None:
            raise HttpProviderError("PROVIDER_TRANSPORT_UNAVAILABLE")
        try:
            response = await client.post(
                self.endpoint,
                content=request.payload_json,
                headers=headers,
            )
        except httpx.TimeoutException:
            raise HttpTransientProviderError("PROVIDER_TIMEOUT") from None
        except httpx.HTTPError:
            raise HttpTransientProviderError("PROVIDER_TRANSPORT_UNAVAILABLE") from None
        if response.status_code in {401, 403}:
            raise HttpProviderError("PROVIDER_AUTHORIZATION_FAILED")
        if response.status_code == 429:
            retry_after, remaining, reset_seconds = _parse_rate_limit_headers(
                response.headers
            )
            raise HttpQuotaExceededError(
                "PROVIDER_RATE_LIMITED",
                retry_after_seconds=retry_after,
                rate_limit_remaining=remaining,
                rate_limit_reset_seconds=reset_seconds,
            )
        if response.status_code in {500, 502, 503, 504}:
            retry_after, _, _ = _parse_rate_limit_headers(response.headers)
            raise HttpTransientProviderError(
                "PROVIDER_HTTP_FAILURE", retry_after_seconds=retry_after
            )
        if response.status_code < 200 or response.status_code >= 300:
            raise HttpProviderError("PROVIDER_HTTP_FAILURE")
        try:
            body = response.json()
            result = _parse_response(
                body,
                self.identity,
                self.usage_cost,
                require_system_fingerprint=self.require_system_fingerprint,
                separate_runtime_fingerprint=self.separate_runtime_fingerprint,
            )
        except Exception:
            raise HttpProviderError("PROVIDER_RESPONSE_INVALID") from None
        return result


def _parse_response(
    body: object,
    identity: ProviderIdentity,
    usage_cost: UsageCostSource,
    *,
    require_system_fingerprint: bool = False,
    separate_runtime_fingerprint: bool = False,
) -> ProviderResponse:
    if not isinstance(body, Mapping):
        raise ValueError("response object required")
    if body.get("model") != identity.model_id:
        raise ValueError("reported model differs from configured identity")
    choices = body.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("one completion choice required")
    choice = choices[0]
    if not isinstance(choice, Mapping):
        raise ValueError("choice object required")
    message = choice.get("message")
    if not isinstance(message, Mapping) or not isinstance(message.get("content"), str):
        raise ValueError("text message required")
    fingerprint = body.get("system_fingerprint")
    if fingerprint is not None and (
        not isinstance(fingerprint, str) or not fingerprint.strip()
    ):
        raise ValueError("invalid provider revision")
    if require_system_fingerprint and fingerprint is None:
        raise ValueError("provider system_fingerprint is required")
    raw_usage = body.get("usage")
    if not isinstance(raw_usage, Mapping):
        raise ValueError("usage object required")
    prompt_tokens = raw_usage.get("prompt_tokens")
    completion_tokens = raw_usage.get("completion_tokens")
    if (
        isinstance(prompt_tokens, bool)
        or not isinstance(prompt_tokens, int)
        or isinstance(completion_tokens, bool)
        or not isinstance(completion_tokens, int)
    ):
        raise ValueError("token usage required")
    cost = usage_cost(prompt_tokens, completion_tokens)
    usage = ProviderUsage(prompt_tokens, completion_tokens, cost)
    model_revision = None if separate_runtime_fingerprint else fingerprint
    return ProviderResponse(
        provider_id=identity.provider_id,
        model_id=identity.model_id,
        model_revision=model_revision,
        raw_output=message["content"],
        usage=usage,
        system_fingerprint=fingerprint,
    )


__all__ = [
    "HttpProviderError",
    "HttpQuotaExceededError",
    "OpenAICompatibleHttpProvider",
    "SecretValueSource",
    "UsageCostSource",
]
