# pyright: reportMissingImports=false

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from cap_demo_runtime.core_twin_consistency import (  # noqa: E402
    check_semantic_convergence,
)
from check_consistency import check  # noqa: E402


def _hold_case() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    core = {
        "held": True,
        "lifecycle_state": "CREATED",
        "execution_state": "READY",
        "revision": "rev-hold-2",
    }
    event = {
        "event_type": "production.lot-held",
        "payload": {
            "material_hold_id": "H-1",
            "reason": "inspection anomaly",
            "lot_revision": "rev-hold-2",
        },
    }
    twin = {
        "source_revision": "rev-hold-2",
        "state": {
            "hold_id": "H-1",
            "hold_reason": "inspection anomaly",
        },
    }
    return core, event, twin


def _dispatch_case() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    core = {
        "lifecycle_state": "IN_PRODUCTION",
        "execution_state": "DISPATCHED",
        "revision": "rev-dispatch-3",
    }
    event = {
        "event_type": "production.lot-dispatch-authorized",
        "payload": {
            "dispatch_id": "DSP-1",
            "lot_revision": "rev-dispatch-3",
        },
    }
    twin = {
        "source_revision": "rev-dispatch-3",
        "state": {"dispatchable": True, "dispatch_id": "DSP-1"},
    }
    return core, event, twin


def test_hold_convergence_keeps_lifecycle_and_execution_independent() -> None:
    core, event, twin = _hold_case()
    result = check_semantic_convergence(
        core_state=core,
        event_type=event["event_type"],
        event_payload=event["payload"],
        twin_projection=twin,
    )
    assert result["passed"] is True


@pytest.mark.parametrize(
    ("core_change", "event_change", "twin_change"),
    [
        ({}, {}, {"state": {"hold_id": "H-2", "hold_reason": "inspection anomaly"}}),
        ({}, {}, {"state": {"hold_id": "H-1", "hold_reason": "other"}}),
        (
            {"lifecycle_state": "CREATED"},
            {},
            {
                "state": {
                    "hold_id": "H-1",
                    "hold_reason": "inspection anomaly",
                    "lifecycle": "HELD",
                }
            },
        ),
        ({}, {}, {"source_revision": "wrong"}),
    ],
)
def test_hold_mismatch_fails_closed(
    core_change: dict[str, Any],
    event_change: dict[str, Any],
    twin_change: dict[str, Any],
) -> None:
    core, event, twin = _hold_case()
    core.update(core_change)
    event["payload"].update(event_change)
    twin.update(twin_change)
    result = check_semantic_convergence(
        core_state=core,
        event_type=event["event_type"],
        event_payload=event["payload"],
        twin_projection=twin,
    )
    assert result["passed"] is False


def test_dispatch_convergence_binds_canonical_revision_and_identity() -> None:
    core, event, twin = _dispatch_case()
    result = check_semantic_convergence(
        core_state=core,
        event_type=event["event_type"],
        event_payload=event["payload"],
        twin_projection=twin,
    )
    assert result["passed"] is True


@pytest.mark.parametrize(
    ("core_change", "event_change", "twin_change"),
    [
        ({"revision": "other"}, {}, {}),
        ({}, {"lot_revision": "other"}, {}),
        ({}, {}, {"source_revision": "other"}),
        ({}, {}, {"state": {"dispatchable": False, "dispatch_id": "DSP-1"}}),
        ({}, {}, {"state": {"dispatchable": True, "dispatch_id": "DSP-2"}}),
        (
            {"lifecycle_state": "IN_PRODUCTION"},
            {},
            {
                "state": {
                    "dispatchable": True,
                    "dispatch_id": "DSP-1",
                    "lifecycle": "COMPLETED",
                }
            },
        ),
    ],
)
def test_dispatch_mismatch_fails_closed(
    core_change: dict[str, Any],
    event_change: dict[str, Any],
    twin_change: dict[str, Any],
) -> None:
    core, event, twin = _dispatch_case()
    core.update(core_change)
    event["payload"].update(event_change)
    twin.update(twin_change)
    result = check_semantic_convergence(
        core_state=core,
        event_type=event["event_type"],
        event_payload=event["payload"],
        twin_projection=twin,
    )
    assert result["passed"] is False


def test_consistency_cli_reports_unknown_semantics_as_failure() -> None:
    result = check(
        {
            "world_id": "W",
            "scenario_id": "AV-SCEN-03",
            "run_id": "R-1",
            "source_main_sha": "a" * 40,
            "command": {},
            "outbox": {},
            "event": {"event_type": "production.unknown", "payload": {}},
            "core_after": {},
            "twin": {"projection": {"state": {}}},
            "nats": {},
            "surfaces": {},
        }
    )
    semantic = next(
        item
        for item in result["checks"]
        if item["name"] == "core_twin_semantic_convergence"
    )
    assert semantic["passed"] is False
    assert result["status"] == "FAIL"
