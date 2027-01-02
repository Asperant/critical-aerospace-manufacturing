"""Unit tests for S7-S8 Automation Effect Ledger Core HTTP adapter and Vision BFF reader."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256

import httpx
import pytest
from automation.command import command_digest
from automation.model import ActionBinding, StateRevision, SubmitStatus
from automation.outcome import EffectRequest
from cap_demo_runtime.automation_core_adapter import (
    HttpCoreCommandSubmitter,
    HttpCoreEffectReader,
)


def test_http_core_submitter_rejects_unapproved_command_type() -> None:
    submitter = HttpCoreCommandSubmitter("http://demo-core:8081")
    with pytest.raises(ValueError, match="PlaceLotOnHold"):
        submitter.submit({"command_type": "DispatchLot", "command_id": "c1"})


def test_http_core_submitter_and_effect_reader_roundtrip() -> None:
    cmd = {
        "command_id": "cmd-hold-1",
        "idempotency_key": "idem-hold-1",
        "command_type": "PlaceLotOnHold",
        "world_id": "DEMO-WORLD",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/commands":
            return httpx.Response(
                200, json={"status": "ACCEPTED", "outcome_id": "out-1"}
            )
        if (
            request.method == "GET"
            and request.url.path == "/internal/v1/effects/cmd-hold-1"
        ):
            return httpx.Response(
                200,
                json={
                    "status": "ACCEPTED",
                    "outcome_id": "out-1",
                    "command_id": "cmd-hold-1",
                    "idempotency_key": "idem-hold-1",
                    "command_type": "PlaceLotOnHold",
                    "target_type": "Lot",
                    "target_id": "DEMO-LOT-001",
                    "world_id": "DEMO-WORLD",
                    "event_id": "evt-hold-1",
                },
            )
        if (
            request.method == "GET"
            and request.url.path == "/internal/v1/effects/cmd-missing"
        ):
            return httpx.Response(
                200,
                json={
                    "status": "NOT_FOUND",
                    "command_id": "cmd-missing",
                    "world_id": "DEMO-WORLD",
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    submitter = HttpCoreCommandSubmitter("http://demo-core:8081", http_client=client)
    outcome = submitter.submit(cmd)
    assert outcome.status is SubmitStatus.ACCEPTED
    assert outcome.outcome_id == "out-1"

    reader = HttpCoreEffectReader("http://demo-core:8081", http_client=client)
    binding = ActionBinding(
        action_id="act-1",
        world_id="DEMO-WORLD",
        environment_id="DEMO",
        proposal_id="prop-1",
        proposal_revision="1",
        plan_id="plan-1",
        plan_digest="sha256:" + "a" * 64,
        plan_producer_id="scheduler-service",
        command_type="PlaceLotOnHold",
        command_version=1,
        target_type="Lot",
        target_id="DEMO-LOT-001",
        command_digest=command_digest(cmd),
        state_basis=StateRevision(
            "twin", "twin-r1", datetime(2026, 12, 31, tzinfo=UTC)
        ),
    )
    rec = reader.lookup(binding, "cmd-hold-1", "idem-hold-1")
    assert rec is not None
    assert rec.status == SubmitStatus.ACCEPTED.value
    assert rec.outcome_id == "out-1"
    assert rec.well_formed()

    missing = reader.lookup(binding, "cmd-missing", "idem-missing")
    assert missing is not None
    assert missing.status == "UNKNOWN"
    assert missing.well_formed()

    missing = reader.find(
        EffectRequest(
            action_id="act-missing",
            world_id="DEMO-WORLD",
            command_id="cmd-missing",
            idempotency_key="idem-missing",
            command_digest=command_digest(cmd),
            command_type="PlaceLotOnHold",
            target_type="Lot",
            target_id="DEMO-LOT-001",
            material_hold_id="hold-missing",
            hold_reason="defect detected",
        )
    )
    assert missing is not None
    assert missing.status == "NOT_FOUND"
    assert sha256(json.dumps(cmd, sort_keys=True).encode()).hexdigest()
