from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from ai_intelligence.predictive.runtime_composition import (
    PredictionConnectionError,
    connect_prediction_runtime_from_environment,
)

ROOT = Path(__file__).resolve().parents[3]
NATS_URL = "nats://cap-ai-predictions:example-password@nats:4222"
ENV = {
    "CAP_AI_NATS_URL": NATS_URL,
    "CAP_AI_PREDICTION_STREAM": "AI_PREDICTIONS",
    "CAP_AI_PREDICTION_SUBJECT": "ai.prediction.v1",
}


class _JetStream:
    async def publish(self, subject: str, payload: bytes, *, headers: dict[str, str]):
        del subject, payload, headers
        return None


class _Connection:
    def __init__(self) -> None:
        self.drained = False
        self.closed = False

    def jetstream(self) -> _JetStream:
        return _JetStream()

    async def drain(self) -> None:
        self.drained = True

    async def close(self) -> None:
        self.closed = True


def test_environment_connector_uses_exact_principal_and_closes_owned_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        import ai_intelligence.predictive.runtime_composition as composition

        calls: list[dict[str, Any]] = []
        connection = _Connection()

        async def fake_connect(**kwargs: Any) -> _Connection:
            calls.append(kwargs)
            return connection

        monkeypatch.setattr(composition.nats, "connect", fake_connect)
        connected = await connect_prediction_runtime_from_environment(
            ROOT, adapters={}, environ=ENV
        )

        assert calls == [
            {
                "servers": [NATS_URL],
                "name": "cap-ai-intelligence-predictions",
                "connect_timeout": 5,
            }
        ]
        assert connected.runtime is not None
        await connected.aclose()
        assert connection.drained
        assert not connection.closed

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "overrides",
    [
        {"CAP_AI_NATS_URL": "nats://cap-ai-intelligence:secret@nats:4222"},
        {"CAP_AI_NATS_URL": "nats://cap-ai-predictions:secret@other:4222"},
        {"CAP_AI_PREDICTION_STREAM": "CAP_EVENTS"},
        {"CAP_AI_PREDICTION_SUBJECT": "core.command.v1"},
        {"CAP_AI_NATS_URL": ""},
    ],
)
def test_environment_connector_rejects_identity_and_contract_mismatch(
    overrides: dict[str, str],
) -> None:
    async def scenario() -> None:
        with pytest.raises(PredictionConnectionError):
            await connect_prediction_runtime_from_environment(
                ROOT, adapters={}, environ={**ENV, **overrides}
            )

    asyncio.run(scenario())


def test_nats_connection_failure_does_not_echo_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        import ai_intelligence.predictive.runtime_composition as composition

        async def fail_connect(**kwargs: Any) -> None:
            del kwargs
            raise RuntimeError(NATS_URL)

        monkeypatch.setattr(composition.nats, "connect", fail_connect)
        with pytest.raises(PredictionConnectionError) as caught:
            await connect_prediction_runtime_from_environment(
                ROOT, adapters={}, environ=ENV
            )
        assert str(caught.value) == "AI_PREDICTION_BROKER_UNAVAILABLE"
        assert "example-password" not in str(caught.value)

    asyncio.run(scenario())
