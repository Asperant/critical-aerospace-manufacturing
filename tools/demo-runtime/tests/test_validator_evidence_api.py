"""HTTP API tests for durable Validator Evidence retrieval."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from cap_demo_runtime.validator_api import create_validator_app
from cap_service_auth import ServiceAuthError, ServicePrincipal
from fastapi.testclient import TestClient
from schedule_validator.model import (
    VALIDATOR_ID,
    VALIDATOR_VERSION,
    CandidateReport,
    Status,
    ValidationReport,
)
from schedule_validator.store import (
    InMemoryValidationEvidenceStore,
    build_bound_validation_evidence,
)

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
DIGEST = "sha256:" + ("a" * 64)
REV_FP = "rev-fp-v1:" + ("b" * 64)


class _FakeVerifier:
    def verify(self, token: str) -> ServicePrincipal:
        if token == "valid":
            return ServicePrincipal(
                client_id="cap-core-schedule-activation-facts-reader",
                audience="schedule-validator",
                scopes=frozenset({"validator:schedule-evidence:read"}),
                subject="cap-core",
                expires_at=NOW,
            )
        if token == "wrong-client":
            return ServicePrincipal(
                client_id="cap-ai-intelligence",
                audience="schedule-validator",
                scopes=frozenset({"validator:schedule-evidence:read"}),
                subject="cap-ai",
                expires_at=NOW,
            )
        raise ServiceAuthError("INVALID_TOKEN")


def test_validator_http_api_auth_and_retrieval() -> None:
    body: dict[str, object] = {
        "contract_version": "scheduler.recovery-plan.v1",
        "recovery_plan_id": "plan-1",
        "world_id": "DEMO-WORLD",
        "candidate_schedules": [
            {
                "candidate_id": "cand-1",
                "assignments": [
                    {"lot_id": "LOT-1", "visit_id": "VIS-1", "equipment_id": "EQ-1"}
                ],
            }
        ],
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    body["content_digest"] = "sha256:" + hashlib.sha256(raw).hexdigest()
    report = ValidationReport(
        status=Status.VALID,
        validator_id=VALIDATOR_ID,
        validator_version=VALIDATOR_VERSION,
        checked_at=NOW,
        world_id="DEMO-WORLD",
        snapshot_revision=DIGEST,
        plan_id="plan-1",
        plan_content_digest=str(body["content_digest"]),
        recommended_candidate_id="cand-1",
        plan_violations=(),
        candidates=(CandidateReport("cand-1", Status.VALID, ()),),
        unverified=(),
    )
    record = build_bound_validation_evidence(
        evidence_id="ev-http-1",
        report=report,
        plan_wire=body,
        proposal_id="prop-1",
        schedule_id="sched-1",
        schedule_revision="sched-r1",
        world_id="DEMO-WORLD",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision_id=REV_FP,
        source_digest=DIGEST,
    )
    store = InMemoryValidationEvidenceStore()
    store.save(record)
    client = TestClient(create_validator_app(store=store, verifier=_FakeVerifier()))  # type: ignore[arg-type]

    assert (
        client.get(
            "/internal/v1/schedule-validation-evidence/ev-http-1?world_id=DEMO-WORLD&run_id=run-1&branch_id=PRIMARY",
            headers={"Authorization": "Bearer valid"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/internal/v1/schedule-validation-evidence/ev-http-1?world_id=OTHER&run_id=run-1&branch_id=PRIMARY",
            headers={"Authorization": "Bearer valid"},
        ).status_code
        == 409
    )
    assert (
        client.get(
            "/internal/v1/schedule-validation-evidence/missing?world_id=DEMO-WORLD&run_id=run-1&branch_id=PRIMARY",
            headers={"Authorization": "Bearer valid"},
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/internal/v1/schedule-validation-evidence/ev-http-1?world_id=DEMO-WORLD&run_id=run-1&branch_id=PRIMARY",
            headers={"Authorization": "Bearer wrong-client"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/v1/schedule-validation-evidence/ev-http-1?world_id=DEMO-WORLD&run_id=run-1&branch_id=PRIMARY",
        ).status_code
        == 401
    )
