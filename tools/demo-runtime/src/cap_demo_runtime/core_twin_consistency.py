"""Fail-closed semantic checks for Core effects represented in the Twin."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def check_semantic_convergence(
    *,
    core_state: Mapping[str, Any],
    event_type: str,
    event_payload: Mapping[str, Any],
    twin_projection: Mapping[str, Any],
) -> dict[str, Any]:
    """Check that the Twin represents a verified Core hold or dispatch effect.

    Optional lifecycle and execution fields are checked when present. A material
    hold remains an independent state dimension and cannot replace lifecycle.
    Unknown event types or missing bindings fail closed.
    """
    twin_state_value = twin_projection.get("state")
    twin_state = twin_state_value if isinstance(twin_state_value, Mapping) else {}
    lifecycle_matches = twin_state.get("lifecycle") is None or twin_state.get(
        "lifecycle"
    ) == core_state.get("lifecycle_state")
    execution_matches = twin_state.get("execution_state") is None or twin_state.get(
        "execution_state"
    ) == core_state.get("execution_state")

    if event_type == "production.lot-held":
        expected_hold_id = event_payload.get("material_hold_id")
        expected_reason = event_payload.get("reason")
        expected_revision = event_payload.get("lot_revision")
        passed = (
            core_state.get("held") is True
            and isinstance(expected_hold_id, str)
            and bool(expected_hold_id)
            and twin_state.get("hold_id") == expected_hold_id
            and twin_state.get("hold_reason") == expected_reason
            and core_state.get("revision") == expected_revision
            and twin_projection.get("source_revision") == expected_revision
            and lifecycle_matches
            and execution_matches
        )
        detail = (
            "Core active hold and Twin hold identity/reason agree; lifecycle and "
            "execution remain independent"
        )
    elif event_type == "production.lot-dispatch-authorized":
        expected_dispatch_id = event_payload.get("dispatch_id")
        expected_revision = event_payload.get("lot_revision")
        passed = (
            core_state.get("execution_state") == "DISPATCHED"
            and isinstance(expected_dispatch_id, str)
            and bool(expected_dispatch_id)
            and twin_state.get("dispatchable") is True
            and twin_state.get("dispatch_id") == expected_dispatch_id
            and core_state.get("revision") == expected_revision
            and twin_projection.get("source_revision") == expected_revision
            and lifecycle_matches
            and execution_matches
        )
        detail = (
            "Core dispatch revision and Twin authorized-dispatch projection agree "
            "without changing lifecycle or execution semantics"
        )
    else:
        passed = False
        detail = "unsupported or missing Core effect; semantic convergence is UNKNOWN"

    return {
        "passed": passed,
        "detail": detail,
        "event_type": event_type,
    }
