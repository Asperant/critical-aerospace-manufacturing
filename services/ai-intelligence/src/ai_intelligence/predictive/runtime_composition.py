"""Production composition for the common prediction serving boundary.

Callers supply only already verified model packages adapted to the common
prediction shape and an already connected JetStream client. This module owns
the canonical contract validator and publication adapter; it does not resolve
or promote model packages, create credentials, or start shared infrastructure.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from cap_contracts import BoundaryValidator, Registry

from ..prediction import (
    PREDICTION_CONTRACT_ID,
    JetStreamContext,
    JetStreamEventPublisher,
    PredictionEventPublisher,
)
from .serving import PredictionAdapter, PredictionRuntime, PredictionType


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
