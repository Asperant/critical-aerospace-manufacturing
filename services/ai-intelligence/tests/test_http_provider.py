from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
import pytest
from ai_intelligence.behavior import ProviderIdentity, ProviderMode
from ai_intelligence.http_provider import (
    HttpProviderError,
    OpenAICompatibleHttpProvider,
)
from ai_intelligence.provider import AuthorizedProviderRequest

IDENTITY = ProviderIdentity(
    provider_id="local-openai-compatible",
    model_id="model-2026-12",
    mode=ProviderMode.LOCAL,
    provider_version="chat-completions-v1",
    model_revision=None,
)
REQUEST = AuthorizedProviderRequest(
    agent_run_id="59e11450-19a6-4df2-90c5-e021b35cba16",
    task_type="ROOT_CAUSE_ANALYSIS",
    behavior_bundle_version="sha256:bundle",
    payload_json=b'{"model":"model-2026-12","messages":[]}',
    payload_sha256="a" * 64,
)


def _provider(
    handler: httpx.AsyncBaseTransport | None = None,
    *,
    secret_source=None,
) -> OpenAICompatibleHttpProvider:
    client = httpx.AsyncClient(transport=handler) if handler is not None else None
    return OpenAICompatibleHttpProvider(
        identity=IDENTITY,
        endpoint="http://llm.test/v1/chat/completions",
        usage_cost=lambda _input, _output: Decimal("0"),
        secret_source=secret_source,
        _client=client,
    )


def test_sends_exact_audited_payload_and_returns_usage() -> None:
    observed: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(
            200,
            json={
                "model": IDENTITY.model_id,
                "system_fingerprint": "fp-7",
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 17, "completion_tokens": 9},
            },
        )

    async def run():
        provider = _provider(httpx.MockTransport(handle))
        try:
            return await provider.complete(REQUEST)
        finally:
            await provider.aclose()

    response = asyncio.run(run())

    assert len(observed) == 1
    assert observed[0].content == REQUEST.payload_json
    assert observed[0].url.path == "/v1/chat/completions"
    assert response.provider_id == IDENTITY.provider_id
    assert response.model_id == IDENTITY.model_id
    assert response.model_revision == "fp-7"
    assert response.raw_output == '{"ok":true}'
    assert response.usage is not None
    assert response.usage.input_tokens == 17
    assert response.usage.output_tokens == 9


def test_credential_is_sent_only_to_configured_endpoint_and_not_in_repr() -> None:
    observed_headers: list[httpx.Headers] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        observed_headers.append(request.headers)
        return httpx.Response(
            200,
            json={
                "model": IDENTITY.model_id,
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    secret = "opaque-test-secret"

    async def run() -> None:
        provider = _provider(httpx.MockTransport(handle), secret_source=lambda: secret)
        try:
            await provider.complete(REQUEST)
            assert secret not in repr(provider)
            assert observed_headers[0]["Authorization"] == f"Bearer {secret}"
        finally:
            await provider.aclose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "PROVIDER_AUTHORIZATION_FAILED"),
        (403, "PROVIDER_AUTHORIZATION_FAILED"),
        (429, "PROVIDER_RATE_LIMITED"),
        (503, "PROVIDER_HTTP_FAILURE"),
    ],
)
def test_http_failures_are_stable_and_payload_free(status: int, expected: str) -> None:
    async def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="provider detail must not escape")

    async def run() -> str:
        provider = _provider(httpx.MockTransport(handle))
        try:
            with pytest.raises(HttpProviderError) as error:
                await provider.complete(REQUEST)
        finally:
            await provider.aclose()
        assert "provider detail" not in str(error.value)
        return error.value.code

    assert asyncio.run(run()) == expected


def test_mismatched_model_and_missing_usage_fail_closed() -> None:
    async def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": "other-model", "choices": [{"message": {"content": "x"}}]},
        )

    async def run() -> str:
        provider = _provider(httpx.MockTransport(handle))
        try:
            with pytest.raises(HttpProviderError) as error:
                await provider.complete(REQUEST)
        finally:
            await provider.aclose()
        return error.value.code

    assert asyncio.run(run()) == "PROVIDER_RESPONSE_INVALID"


def test_endpoint_must_be_explicit_chat_completions_url() -> None:
    with pytest.raises(ValueError, match="explicit Chat Completions endpoint"):
        OpenAICompatibleHttpProvider(
            identity=IDENTITY,
            endpoint="https://user:password@llm.test/chat/completions?debug=1",
            usage_cost=lambda _input, _output: Decimal("0"),
        )
