from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from cap_demo_runtime import core_api
from cap_demo_runtime.hitl_enforcement import (
    HitlRejectedError,
    HitlUnavailableError,
    canonical_binding_sha256,
)
from cap_demo_runtime.service_auth import DISPATCH_LOT_CLIENT_ID, DISPATCH_LOT_SCOPE
from fastapi.testclient import TestClient
from manufacturing_core.commands import (
    CommandOutcome,
    EffectVerificationStatus,
    OutcomeStatus,
)


def _valid_binding(
    *,
    action_type: str = "PlaceLotOnHold.v1",
    lot_id: str = "LOT-1",
    world_id: str = "DEMO-WORLD",
    expected_revision: str = "rev-1",
    idempotency_key: str = "idem-1",
    operation_id: str = "op-1",
    requested_by: str = "user-requester",
    expires_at: str | None = None,
) -> dict[str, Any]:
    exp = expires_at or (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    return {
        "action_type": action_type,
        "directive_id": "dir-1",
        "directive_revision": "drev-1",
        "action_proposal_id": "prop-1",
        "proposal_revision": "sha256:" + ("a" * 64),
        "recovery_plan_id": "plan-1",
        "recovery_plan_content_digest": "b" * 64,
        "schedule_candidate_id": None,
        "target": lot_id,
        "target_scope": {"target_id": lot_id, "lot_id": lot_id},
        "target_revision": expected_revision,
        "world_id": world_id,
        "run_id": "run-1",
        "branch_id": "PRIMARY",
        "base_revision": expected_revision,
        "expected_revision": expected_revision,
        "decision_context_version": "ctx-1",
        "authority": {
            "risk_class": "R2",
            "policy_id": "cap-rework-policy",
            "policy_version": "cap-rework-policy-v1",
            "action_id": "PlaceLotOnHold",
            "action_version": 1,
            "variant": None,
            "authority_level": "L2",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "HITL_TEST",
            "hard_human_required": True,
            "dual_approval_required": False,
            "required_approver_roles": ["ops-manager"],
            "required_approval_count": 1,
        },
        "policy_version": "cap-rework-policy-v1",
        "expires_at": exp,
        "idempotency_key": idempotency_key,
        "route_visit_id": "rv-1",
        "operation_id": operation_id,
        "requested_by": requested_by,
    }


def _hold_command(
    *,
    lot_id: str = "LOT-1",
    world_id: str = "DEMO-WORLD",
    expected_revision: str = "rev-1",
    idempotency_key: str = "idem-1",
) -> dict[str, Any]:
    return {
        "command_type": "PlaceLotOnHold",
        "command_version": 1,
        "command_id": str(uuid4()),
        "idempotency_key": idempotency_key,
        "world_id": world_id,
        "correlation_id": "corr-1",
        "target": {"entity_type": "Lot", "entity_id": lot_id},
        "expected": {"expected_revision": expected_revision},
        "hold_reason": "inspection hold",
        "material_hold_id": "hold-1",
    }


def _dispatch_command(
    *,
    lot_id: str = "LOT-1",
    world_id: str = "DEMO-WORLD",
    expected_revision: str = "rev-1",
    idempotency_key: str = "idem-dispatch-1",
    operation_id: str = "op-1",
) -> dict[str, Any]:
    return {
        "command_type": "DispatchLot",
        "command_version": 1,
        "command_id": str(uuid4()),
        "idempotency_key": idempotency_key,
        "world_id": world_id,
        "correlation_id": "corr-dispatch-1",
        "target": {"entity_type": "Lot", "entity_id": lot_id},
        "expected": {"expected_revision": expected_revision},
        "operation_id": operation_id,
        "resource_id": "RES-1",
    }


class _FakeConn:
    def __init__(self, *, lot_rev: str | None = "rev-1") -> None:
        self.lot_rev = lot_rev
        self.ledger: dict[str, Any] = {}
        self.intents: dict[str, dict[str, str]] = {}
        self.mutations: list[str] = []

    def __enter__(self) -> _FakeConn:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def transaction(self) -> _FakeConn:
        return self

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        if "FROM core.approval_execution_intent" in sql:
            row = self.intents.get(params[0])
            return SimpleNamespace(fetchone=lambda: row)
        if "INSERT INTO core.approval_execution_intent" in sql:
            key, apr_id, digest, fp = params
            self.intents.setdefault(
                key,
                {
                    "approval_request_id": apr_id,
                    "binding_sha256": digest,
                    "command_fingerprint": fp,
                    "status": "CONSUMING",
                },
            )
            return SimpleNamespace(fetchone=lambda: None)
        if "UPDATE core.approval_execution_intent" in sql:
            key = params[0]
            if key in self.intents:
                self.intents[key]["status"] = "COMMITTED"
            return SimpleNamespace(fetchone=lambda: None)
        return SimpleNamespace(fetchone=lambda: None)


class _FakeVerifier:
    def __init__(self, *, approver_id: str = "user-approver") -> None:
        self.approver_id = approver_id
        self.verify_calls = 0
        self.consume_calls = 0
        self.consumed: dict[str, tuple[str, str]] = {}
        self.raise_on_verify: Exception | None = None
        self.raise_on_consume: Exception | None = None
        self.override_digest: str | None = None

    def verify(
        self, *, approval_request_id: str, binding: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        self.verify_calls += 1
        if self.raise_on_verify is not None:
            raise self.raise_on_verify
        if approval_request_id in self.consumed:
            raise HitlRejectedError("approval request has already been consumed")
        now = datetime.now(UTC)
        digest = self.override_digest or canonical_binding_sha256(binding)
        return {
            "schema_version": "approval-verification-result.v2",
            "approval_request_id": approval_request_id,
            "approval_record_ids": ["rec-1"],
            "binding_sha256": digest,
            "authenticated_consumer_id": "cap-core-approval",
            "approver_ids": [self.approver_id],
            "policy_version": binding["policy_version"],
            "expires_at": binding["expires_at"],
            "verified_at": now.isoformat(),
            "world_id": binding["world_id"],
            "run_id": binding["run_id"],
            "branch_id": binding["branch_id"],
            "requester_id": binding["requested_by"],
            "approvers": [
                {
                    "principal_id": self.approver_id,
                    "actor_type": "HUMAN",
                    "role": "ops-manager",
                }
            ],
        }

    def consume(
        self, *, approval_request_id: str, binding: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        self.consume_calls += 1
        if self.raise_on_consume is not None:
            raise self.raise_on_consume
        digest = canonical_binding_sha256(binding)
        idem = str(binding["idempotency_key"])
        existing = self.consumed.get(approval_request_id)
        if existing is not None and existing != (idem, digest):
            raise HitlRejectedError("approval already consumed by another binding")
        self.consumed[approval_request_id] = (idem, digest)
        return {
            "schema_version": "approval-consumption-receipt.v1",
            "consumption_id": "cons-1",
            "approval_request_id": approval_request_id,
            "approval_record_ids": ["rec-1"],
            "idempotency_key": idem,
            "binding_sha256": digest,
            "authenticated_consumer_id": "cap-core-approval",
            "expires_at": binding["expires_at"],
            "consumed_at": datetime.now(UTC).isoformat(),
        }


def _setup_app(
    monkeypatch: pytest.MonkeyPatch,
    *,
    conn: _FakeConn,
    verifier: _FakeVerifier | None,
    crash_after_consume: bool = False,
) -> TestClient:
    monkeypatch.setenv(
        "CAP_PG_DSN", "postgresql://cap_core_runtime:x@postgres:5432/cap"
    )
    monkeypatch.setenv("CAP_WORLD_ID", "DEMO-WORLD")
    monkeypatch.setenv("CAP_CORE_PERMISSIONS", "core.lot.place_hold")
    monkeypatch.delenv("CAP_CORE_HITL_URL", raising=False)
    monkeypatch.setattr(core_api, "_connect", lambda _settings: conn)
    monkeypatch.setattr(core_api, "_event_id", lambda _conn, cid: f"evt-{cid}")
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: SimpleNamespace(
            verify=lambda token: SimpleNamespace(
                client_id=DISPATCH_LOT_CLIENT_ID,
                scopes=frozenset({DISPATCH_LOT_SCOPE}),
                require_scope=lambda s: None,
            )
        ),
    )

    from cap_demo_runtime import hitl_enforcement as he

    class _FakeLedger:
        def __init__(self, c: _FakeConn) -> None:
            self.c = c

        def get_by_idempotency(self, key: str) -> Any:
            return self.c.ledger.get(key)

    class _FakeRepo:
        def __init__(self, c: _FakeConn) -> None:
            self.c = c

        def lot_revision(self, _lot_id: str) -> str | None:
            return self.c.lot_rev

    class _FakeService:
        def __init__(self, c: _FakeConn) -> None:
            self.c = c

        def place_lot_on_hold(
            self, _perms: Any, cmd: Any, **_kw: Any
        ) -> CommandOutcome:
            if crash_after_consume and cmd.idempotency_key not in self.c.ledger:
                raise RuntimeError("simulated crash before Core commit")
            self.c.mutations.append(cmd.command_type.value)
            out = CommandOutcome(
                outcome_id=uuid4(),
                command_id=cmd.command_id,
                idempotency_key=cmd.idempotency_key,
                command_type=cmd.command_type,
                command_version=1,
                status=OutcomeStatus.ACCEPTED,
                world_id=cmd.world_id,
                correlation_id=cmd.correlation_id,
                effect_verification=EffectVerificationStatus.NOT_VERIFIED,
            )
            self.c.ledger[cmd.idempotency_key] = out
            return out

        def dispatch_lot(self, _perms: Any, cmd: Any, **_kw: Any) -> CommandOutcome:
            self.c.mutations.append(cmd.command_type.value)
            out = CommandOutcome(
                outcome_id=uuid4(),
                command_id=cmd.command_id,
                idempotency_key=cmd.idempotency_key,
                command_type=cmd.command_type,
                command_version=1,
                status=OutcomeStatus.ACCEPTED,
                world_id=cmd.world_id,
                correlation_id=cmd.correlation_id,
                effect_verification=EffectVerificationStatus.NOT_VERIFIED,
            )
            self.c.ledger[cmd.idempotency_key] = out
            return out

    monkeypatch.setattr(he, "PostgresCommandLedger", _FakeLedger)
    monkeypatch.setattr(he, "TransitionRepository", _FakeRepo)
    monkeypatch.setattr(he, "CoreTransitionService", _FakeService)

    app = core_api.create_app(hitl_verifier=verifier, require_hitl_approval=True)
    return TestClient(app)


def test_approved_place_lot_on_hold_and_dispatch_lot_succeed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConn()
    verifier = _FakeVerifier()
    client = _setup_app(monkeypatch, conn=conn, verifier=verifier)

    hold_resp = client.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-hold-1",
            "binding": _valid_binding(),
            "command": _hold_command(),
        },
    )
    assert hold_resp.status_code == 200
    assert hold_resp.json()["status"] == "ACCEPTED"
    assert verifier.verify_calls == 1
    assert verifier.consume_calls == 1
    assert conn.intents["idem-1"]["status"] == "COMMITTED"

    disp_resp = client.post(
        "/v1/commands",
        headers={"Authorization": "Bearer dispatch"},
        json={
            "approval_request_id": "apr-disp-1",
            "binding": _valid_binding(
                action_type="DispatchLot.v1", idempotency_key="idem-dispatch-1"
            ),
            "command": _dispatch_command(),
        },
    )
    assert disp_resp.status_code == 200
    assert disp_resp.json()["status"] == "ACCEPTED"
    assert conn.mutations == ["PlaceLotOnHold", "DispatchLot"]


def test_unapproved_expired_stale_mismatch_self_approved_and_replay_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConn(lot_rev="rev-1")
    verifier = _FakeVerifier()
    client = _setup_app(monkeypatch, conn=conn, verifier=verifier)

    # 1. Unapproved bare command
    r_unapproved = client.post("/v1/commands", json=_hold_command())
    assert r_unapproved.status_code == 403
    assert verifier.verify_calls == 0
    assert conn.mutations == []

    # 2. Expired approval
    expired = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    r_expired = client.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-exp",
            "binding": _valid_binding(expires_at=expired),
            "command": _hold_command(),
        },
    )
    assert r_expired.status_code == 403
    assert verifier.consume_calls == 0
    assert conn.mutations == []

    # 3. Stale revision (does NOT consume approval)
    r_stale = client.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-stale",
            "binding": _valid_binding(expected_revision="rev-old"),
            "command": _hold_command(expected_revision="rev-old"),
        },
    )
    assert r_stale.status_code == 409
    assert verifier.consume_calls == 0
    assert conn.mutations == []

    # 4. Binding mismatch (wrong lot_id)
    r_mismatch = client.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-mismatch",
            "binding": _valid_binding(lot_id="LOT-OTHER"),
            "command": _hold_command(lot_id="LOT-1"),
        },
    )
    assert r_mismatch.status_code == 403
    assert verifier.consume_calls == 0
    assert conn.mutations == []

    # 5. Self-approved (requested_by == approver_id)
    verifier_self = _FakeVerifier(approver_id="user-requester")
    client_self = _setup_app(monkeypatch, conn=conn, verifier=verifier_self)
    r_self = client_self.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-self",
            "binding": _valid_binding(requested_by="user-requester"),
            "command": _hold_command(),
        },
    )
    assert r_self.status_code == 403
    assert verifier_self.consume_calls == 0
    assert conn.mutations == []

    # 6. Replayed approval with a different idempotency_key
    verifier.consumed["apr-used"] = ("idem-other", "0" * 64)
    r_replay = client.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-used",
            "binding": _valid_binding(idempotency_key="idem-new"),
            "command": _hold_command(idempotency_key="idem-new"),
        },
    )
    assert r_replay.status_code == 403
    assert conn.mutations == []


def test_crash_retry_after_consume_and_post_commit_idempotent_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConn()
    verifier = _FakeVerifier()
    crashing_client = _setup_app(
        monkeypatch, conn=conn, verifier=verifier, crash_after_consume=True
    )
    payload = {
        "approval_request_id": "apr-crash-1",
        "binding": _valid_binding(idempotency_key="idem-crash-1"),
        "command": _hold_command(idempotency_key="idem-crash-1"),
    }
    r1 = crashing_client.post("/v1/commands", json=payload)
    assert r1.status_code == 503
    assert verifier.verify_calls == 1
    assert verifier.consume_calls == 1
    assert conn.intents["idem-crash-1"]["status"] == "CONSUMING"
    assert conn.mutations == []

    # Retry with same idempotency_key: skips verify, recovers consume receipt, commits once!
    recovering_client = _setup_app(
        monkeypatch, conn=conn, verifier=verifier, crash_after_consume=False
    )
    r2 = recovering_client.post("/v1/commands", json=payload)
    assert r2.status_code == 200
    assert r2.json()["status"] == "ACCEPTED"
    assert verifier.verify_calls == 1  # verify NOT called again
    assert verifier.consume_calls == 2
    assert conn.intents["idem-crash-1"]["status"] == "COMMITTED"
    assert conn.mutations == ["PlaceLotOnHold"]

    # Third call (post-commit replay): returns committed outcome without calling HITL!
    r3 = recovering_client.post("/v1/commands", json=payload)
    assert r3.status_code == 200
    assert verifier.verify_calls == 1
    assert verifier.consume_calls == 2


def test_hitl_unavailable_and_misconfigured_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConn()
    verifier = _FakeVerifier()
    verifier.raise_on_verify = HitlUnavailableError("HITL unreachable")
    client = _setup_app(monkeypatch, conn=conn, verifier=verifier)

    r_unavail = client.post(
        "/v1/commands",
        json={
            "approval_request_id": "apr-unavail",
            "binding": _valid_binding(),
            "command": _hold_command(),
        },
    )
    assert r_unavail.status_code == 503
    assert conn.mutations == []

    # Misconfigured CAP_CORE_HITL_URL without credentials fails closed (503)
    monkeypatch.setenv("CAP_CORE_HITL_URL", "http://hitl-approval:8087")
    monkeypatch.delenv("CAP_CORE_APPROVAL_CLIENT_SECRET", raising=False)
    misconf_client = TestClient(core_api.create_app())
    r_misconf = misconf_client.post("/v1/commands", json=_hold_command())
    assert r_misconf.status_code == 503
    assert conn.mutations == []
