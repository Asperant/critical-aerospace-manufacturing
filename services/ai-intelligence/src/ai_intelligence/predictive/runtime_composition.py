"""Production composition for the common prediction serving boundary.

Callers supply only already verified model packages adapted to the common
prediction shape and an already connected JetStream client. This module owns
the canonical contract validator and publication adapter; it does not resolve
or promote model packages, create credentials, or start shared infrastructure.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import nats
from cap_contracts import BoundaryValidator, Registry

from ..prediction import (
    PREDICTION_CONTRACT_ID,
    PREDICTION_SUBJECT,
    JetStreamContext,
    JetStreamEventPublisher,
    PredictionEventPublisher,
)
from .serving import PredictionAdapter, PredictionRuntime, PredictionType

PREDICTION_STREAM_NAME = "AI_PREDICTIONS"
NATS_URL_ENV = "CAP_AI_NATS_URL"
PREDICTION_STREAM_ENV = "CAP_AI_PREDICTION_STREAM"
PREDICTION_SUBJECT_ENV = "CAP_AI_PREDICTION_SUBJECT"


class PredictionConnectionError(RuntimeError):
    """Prediction serving cannot safely connect to its configured broker."""


class _NatsConnection(Protocol):
    def jetstream(self) -> JetStreamContext: ...

    async def drain(self) -> None: ...

    async def close(self) -> None: ...


@dataclass(slots=True)
class ConnectedPredictionRuntime:
    """Owned JetStream connection and the prediction runtime using it."""

    runtime: PredictionRuntime
    _connection: _NatsConnection

    async def aclose(self) -> None:
        try:
            await self._connection.drain()
        except Exception:
            await self._connection.close()


def compose_prediction_runtime(
    repo_root: Path,
    *,
    adapters: Mapping[PredictionType | str, PredictionAdapter],
    jetstream: JetStreamContext,
) -> PredictionRuntime:
    """Build one runtime that validates and publishes M1/M2/M3 predictions.

    ``adapters`` must be constructed from digest-verified ModelPackages by the
    deployment owner. An omitted family remains unavailable and fails closed
    when requested. ``jetstream`` must already be connected and authorized for
    the canonical ``ai.prediction.v1`` subject.
    """
    root = repo_root.resolve()
    registry_path = root / "packages/contracts/registry"
    try:
        registry = Registry.load(registry_path)
        declaration = registry.get(PREDICTION_CONTRACT_ID)
        validator = BoundaryValidator(declaration, root)
    except (OSError, ValueError) as error:
        raise RuntimeError("canonical prediction contract is unavailable") from error

    publisher = PredictionEventPublisher(JetStreamEventPublisher(jetstream), validator)
    return PredictionRuntime(adapters, publisher)


async def connect_prediction_runtime_from_environment(
    repo_root: Path,
    *,
    adapters: Mapping[PredictionType | str, PredictionAdapter],
    environ: Mapping[str, str] = os.environ,
) -> ConnectedPredictionRuntime:
    """Connect using the dedicated publish-only NATS identity and exact subject.

    Stream creation is deliberately external to the publisher. Compose must run
    the one-shot `AI_PREDICTIONS` provisioner before starting this connection.
    The URL must identify `cap-ai-predictions`; credentials are never echoed in
    configuration errors or logs.
    """
    url = environ.get(NATS_URL_ENV, "").strip()
    parts = urlsplit(url)
    if (
        parts.scheme != "nats"
        or parts.hostname != "nats"
        or parts.port != 4222
        or parts.username != "cap-ai-predictions"
        or not parts.password
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise PredictionConnectionError("AI_PREDICTION_NATS_IDENTITY_INVALID")
    if environ.get(PREDICTION_STREAM_ENV) != PREDICTION_STREAM_NAME:
        raise PredictionConnectionError("AI_PREDICTION_STREAM_CONFIGURATION_INVALID")
    if environ.get(PREDICTION_SUBJECT_ENV) != PREDICTION_SUBJECT:
        raise PredictionConnectionError("AI_PREDICTION_SUBJECT_CONFIGURATION_INVALID")

    try:
        connection = await nats.connect(
            servers=[url],
            name="cap-ai-intelligence-predictions",
            connect_timeout=5,
        )
    except Exception:
        raise PredictionConnectionError("AI_PREDICTION_BROKER_UNAVAILABLE") from None
    try:
        runtime = compose_prediction_runtime(
            repo_root, adapters=adapters, jetstream=connection.jetstream()
        )
    except Exception:
        await connection.close()
        raise
    return ConnectedPredictionRuntime(runtime=runtime, _connection=connection)
