"""Importable capability diagnostics; this is not a health server.

It states what this package can do today and which real bindings are still absent,
so readiness is never inferred from the package merely importing.
"""

from __future__ import annotations

from dataclasses import dataclass

# Core v1 command fields the guard reads; everything else passes through unchanged.
CONSUMED_COMMAND_FIELDS = (
    "command_type",
    "command_version",
    "command_id",
    "idempotency_key",
    "world_id",
    "correlation_id",
    "causation_id",
    "target.entity_type",
    "target.entity_id",
    "expected.expected_revision",
    "expected.observed_at",
    "expected.max_age_seconds",
)

NOT_BOUND = "NOT_BOUND"


@dataclass(frozen=True)
class PendingBinding:
    """A real producer binding that does not exist yet.

    ``edge``, ``node`` and ``readiness`` restate the canonical WP-AUTO-003 edge from
    docs/05 (checked against it by a test); an empty edge means a required execution
    fact that is not an edge of this WP.
    """

    node: str
    edge: str | None
    readiness: str | None
    state: str = NOT_BOUND


PENDING_BINDINGS = {
    "AI action contract": PendingBinding("DN-AI-ACTCON", "DEP-096", "CONTRACT_READY"),
    "Core typed command contract": PendingBinding(
        "DN-CORE-CMDCON", "DEP-097", "CONTRACT_READY"
    ),
    "Core command execution": PendingBinding(
        "DN-CORE-CMDEXEC", "DEP-098", "INTEGRATION_READY"
    ),
    "HITL approval": PendingBinding("DN-HITL-APPROVAL", "DEP-099", "INTEGRATION_READY"),
    "durable workflow": PendingBinding(
        "DN-AUTO-DURABLE", "DEP-100", "INTEGRATION_READY"
    ),
    "Scheduler plan contract": PendingBinding(
        "DN-SCH-PLANCON", "DEP-101", "CONTRACT_READY"
    ),
    "independent plan validator": PendingBinding("DN-SCH-VALID", None, None),
    "authorization policy adapter": PendingBinding("policy owner", None, None),
    "canonical reconciliation lookup": PendingBinding("DN-CORE-CMDEXEC", None, None),
    "action-to-command mapping (ActionCatalog)": PendingBinding(
        "WP-AUTO-004", None, None
    ),
}


@dataclass(frozen=True)
class Capability:
    revalidation_activity: bool
    guarded_submission: bool
    real_adapters: tuple[str, ...]
    pending_bindings: dict[str, PendingBinding]
    consumed_command_fields: tuple[str, ...]
    ready_for_real_execution: bool


def capabilities() -> Capability:
    return Capability(
        revalidation_activity=True,
        guarded_submission=True,
        real_adapters=(),
        pending_bindings=dict(PENDING_BINDINGS),
        consumed_command_fields=CONSUMED_COMMAND_FIELDS,
        ready_for_real_execution=False,
    )
