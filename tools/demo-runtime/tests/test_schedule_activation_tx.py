"""Tests for two-phase schedule activation TX, HITL consume, retry, and recovery."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import psycopg
import pytest
from cap_authority_policy import AuthorityPolicy
from cap_demo_runtime.hitl_enforcement import canonical_binding_sha256
from cap_demo_runtime.schedule_activation_facts import HttpScheduleActivationFactsPort
from cap_demo_runtime.schedule_activation_tx import (
    build_schedule_activation_consume_binding,
    execute_two_phase_schedule_activation,
    reconcile_stuck_consuming_schedule_intents,
)
from cap_demo_runtime.service_auth import (
    SCHEDULE_ACTIVATION_CLIENT_ID,
    SCHEDULE_ACTIVATION_SCOPE,
)
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    CurrentScheduleSource,
    ScheduleActivationRejected,
    TrustedScheduleActivationPrincipal,
)

NOW = datetime.now(UTC)
DIGEST_1 = "sha256:" + ("a" * 64)
DIGEST_2 = "sha256:" + ("b" * 64)


class _Tok:
    def token(self) -> str:
        return "tok"


class _FakeHitlVerifier:
    def __init__(self) -> None:
        self.consumes: list[tuple[str, str]] = []
        self.consumed_by: dict[str, tuple[str, str]] = {}

    def verify(self, *, approval_request_id: str, binding: Any) -> dict[str, Any]:
        raise NotImplementedError

    def consume(self, *, approval_request_id: str, binding: Any) -> dict[str, Any]:
        idem = str(binding["idempotency_key"])
        if approval_request_id in self.consumed_by:
            prev_idem, _ = self.consumed_by[approval_request_id]
            if prev_idem != idem:
                from cap_demo_runtime.hitl_enforcement import HitlRejectedError

                raise HitlRejectedError("approval already consumed under other key")
        from cap_demo_runtime.hitl_enforcement import canonical_binding_sha256

        sha = canonical_binding_sha256(binding)
        self.consumed_by[approval_request_id] = (idem, sha)
        self.consumes.append((approval_request_id, idem))
        return {
            "schema_version": "approval-consumption-receipt.v1",
            "consumption_id": "cons-1",
            "approval_request_id": approval_request_id,
            "approval_record_ids": ["rec-1"],
            "idempotency_key": idem,
            "binding_sha256": sha,
            "authenticated_consumer_id": "cap-core-approval",
            "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
            "consumed_at": NOW.isoformat(),
        }


class _Cursor:
    def __init__(self, row: Any = None, rows: list[Any] | None = None) -> None:
        self._row = row
        self._rows = rows or []

    def fetchone(self) -> Any:
        return self._row

    def fetchall(self) -> list[Any]:
        return self._rows


class _IntentConn:
    def __init__(
        self,
        intents: dict[str, dict[str, Any]],
        *,
        fail_on_commit_exc: Exception | None = None,
    ) -> None:
        self._intents = intents
        self._fail_exc = fail_on_commit_exc

    def __enter__(self) -> _IntentConn:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def transaction(self):
        return nullcontext()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _Cursor:
        if "WHERE approval_request_id = %s AND idempotency_key <> %s" in sql:
            app_id, key = params
            for k, row in self._intents.items():
                if row["approval_request_id"] == app_id and k != key:
                    return _Cursor({"idempotency_key": k})
            return _Cursor(None)
        if "INSERT INTO core.approval_execution_intent" in sql:
            key, app_id, binding_sha, fp = params[:4]
            if key not in self._intents:
                self._intents[key] = {
                    "idempotency_key": key,
                    "approval_request_id": app_id,
                    "binding_sha256": binding_sha,
                    "command_fingerprint": fp,
                    "status": "CONSUMING",
                    "created_at": NOW - timedelta(minutes=10),
                    "updated_at": NOW - timedelta(minutes=10),
                }
            return _Cursor(None)
        if "FROM core.approval_execution_intent WHERE idempotency_key = %s" in sql:
            return _Cursor(self._intents.get(params[0]))
        if "UPDATE core.approval_execution_intent" in sql:
            if self._fail_exc is not None:
                raise self._fail_exc
            key = params[-1]
            if key in self._intents:
                self._intents[key]["status"] = "COMMITTED"
            return _Cursor(None)
        if "WHERE status = 'CONSUMING' AND updated_at <= %s" in sql:
            cutoff = params[0]
            stuck = [
                r
                for r in self._intents.values()
                if r["status"] == "CONSUMING" and r["updated_at"] <= cutoff
            ]
            return _Cursor(rows=stuck)
        return _Cursor(None)


def _req(idem: str = "idem-1", app_id: str = "approval-1") -> ActivateScheduleRequest:
    return ActivateScheduleRequest(
        command_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        idempotency_key=idem,
        world_id="DEMO-WORLD",
        proposal_id="proposal-1",
        schedule_id="schedule-1",
        schedule_revision="schedule-rev-4",
        run_id="run-1",
        branch_id="PRIMARY",
        validator_evidence_id="validation-1",
        validator_evidence_digest=DIGEST_1,
        approval_id=app_id,
        policy_revision=AuthorityPolicy.load_default().policy_version,
        expires_at=NOW + timedelta(minutes=5),
    )


def _principal() -> TrustedScheduleActivationPrincipal:
    return TrustedScheduleActivationPrincipal(
        client_id=SCHEDULE_ACTIVATION_CLIENT_ID,
        scopes=frozenset({SCHEDULE_ACTIVATION_SCOPE}),
    )


def _port(
    monkeypatch: pytest.MonkeyPatch,
    *,
    req: ActivateScheduleRequest,
    source_fn: Any,
    world_kind: str = "PRIMARY",
) -> HttpScheduleActivationFactsPort:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/internal/v1/worlds/context/query" in url:
            return httpx.Response(
                200,
                json={
                    "world_id": "DEMO-WORLD",
                    "world_kind": world_kind,
                    "simulation_run_id": "run-1",
                    "branch_id": "PRIMARY",
                    "parent_world_id": None,
                },
            )
        if "/internal/v1/schedule-validation-evidence/" in url:
            return httpx.Response(
                200,
                json={
                    "evidence_id": "validation-1",
                    "evidence_digest": DIGEST_1,
                    "validator_id": "schedule-validator",
                    "status": "VALID",
                    "proposal_id": "proposal-1",
                    "schedule_id": "schedule-1",
                    "schedule_revision": "schedule-rev-4",
                    "world_id": "DEMO-WORLD",
                    "run_id": "run-1",
                    "branch_id": "PRIMARY",
                    "source_revision": "rev-fp-v1:" + ("c" * 64),
                    "source_digest": DIGEST_1,
                    "checked_at": (NOW - timedelta(seconds=10)).isoformat(),
                },
            )
        if "/internal/v1/schedule-approval-decision-facts/" in url:
            binding_sha = canonical_binding_sha256(
                build_schedule_activation_consume_binding(
                    req,
                    requester_id="human-proposer",
                    policy_version=req.policy_revision,
                )
            )
            return httpx.Response(
                200,
                json={
                    "schema_version": "hitl.schedule-approval-decision-query.response.v1",
                    "approval_id": req.approval_id,
                    "request_revision": 1,
                    "binding_sha256": binding_sha,
                    "status": "APPROVED",
                    "proposal_id": "proposal-1",
                    "proposal_revision": "schedule-rev-4",
                    "schedule_id": "schedule-1",
                    "schedule_revision": "schedule-rev-4",
                    "world_id": "DEMO-WORLD",
                    "run_id": "run-1",
                    "branch_id": "PRIMARY",
                    "policy_revision": req.policy_revision,
                    "requester_id": "human-proposer",
                    "approver_id": "human-approver",
                    "approver_role": "MANUFACTURING_OPERATIONS",
                    "authenticated": True,
                    "human": True,
                    "approved_at": (NOW - timedelta(seconds=5)).isoformat(),
                    "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
                    "decision_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                },
            )
        return httpx.Response(404)

    orig_client = httpx.Client

    class _MockClient(orig_client):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = httpx.MockTransport(_handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(
        "cap_demo_runtime.schedule_activation_facts.httpx.Client", _MockClient
    )
    tok = _Tok()
    return HttpScheduleActivationFactsPort(
        connection=None,
        request=req,
        scheduler_url="http://scheduler:8088",
        validator_url="http://validator:8089",
        hitl_url="http://hitl-approval:8087",
        simulator_url="http://simulator:8085",
        scheduler_credentials=tok,
        validator_credentials=tok,
        approval_credentials=tok,
        simulator_credentials=tok,
        authority_policy=AuthorityPolicy.load_default(),
        source_reader=source_fn,
    )


class _DummyRepo:
    def __init__(self, _conn: Any) -> None:
        pass

    def activate(self, *_args: Any, **_kwargs: Any) -> bool:
        return True


def test_two_phase_tx_retries_40001_and_40p01_and_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "cap_demo_runtime.schedule_activation_tx.ScheduleActivationRepository",
        _DummyRepo,
    )
    intents: dict[str, dict[str, Any]] = {}
    calls = {"n": 0}

    def _connect() -> psycopg.Connection[Any]:
        calls["n"] += 1
        if calls["n"] == 2:
            return cast(
                psycopg.Connection[Any],
                _IntentConn(
                    intents,
                    fail_on_commit_exc=psycopg.errors.SerializationFailure("40001"),
                ),
            )
        if calls["n"] == 3:
            return cast(
                psycopg.Connection[Any],
                _IntentConn(
                    intents,
                    fail_on_commit_exc=psycopg.errors.DeadlockDetected("40P01"),
                ),
            )
        return cast(psycopg.Connection[Any], _IntentConn(intents))

    src = CurrentScheduleSource(
        world_id="DEMO-WORLD",
        world_kind="PRIMARY",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="rev-fp-v1:" + ("c" * 64),
        source_digest=DIGEST_1,
    )
    req = _req()
    hitl = _FakeHitlVerifier()
    fact, created = execute_two_phase_schedule_activation(
        connect=_connect,
        facts_port=_port(monkeypatch, req=req, source_fn=lambda _c, _w: src),
        request=req,
        principal=_principal(),
        correlation_id="corr-1",
        writer_factory=_DummyRepo,
        hitl_verifier=hitl,
    )
    assert created is True
    assert fact.schedule_id == "schedule-1"
    assert intents["idem-1"]["status"] == "COMMITTED"
    assert len(hitl.consumes) == 1


def test_post_consume_source_drift_rejects_and_blocks_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "cap_demo_runtime.schedule_activation_tx.ScheduleActivationRepository",
        _DummyRepo,
    )
    intents: dict[str, dict[str, Any]] = {}
    reads = {"n": 0}

    def _drifting_source(_c: Any, _w: str) -> CurrentScheduleSource:
        reads["n"] += 1
        digest = DIGEST_1 if reads["n"] == 1 else DIGEST_2
        return CurrentScheduleSource(
            world_id="DEMO-WORLD",
            world_kind="PRIMARY",
            run_id="run-1",
            branch_id="PRIMARY",
            source_revision="rev-fp-v1:" + ("c" * 64),
            source_digest=digest,
        )

    req = _req()
    hitl = _FakeHitlVerifier()
    with pytest.raises(ScheduleActivationRejected, match="SOURCE_DRIFT_AFTER_CONSUME"):
        execute_two_phase_schedule_activation(
            connect=lambda: cast(psycopg.Connection[Any], _IntentConn(intents)),
            facts_port=_port(monkeypatch, req=req, source_fn=_drifting_source),
            request=req,
            principal=_principal(),
            correlation_id="corr-drift",
            writer_factory=_DummyRepo,
            hitl_verifier=hitl,
        )
    assert intents["idem-1"]["status"] == "CONSUMING"

    # Key-swap replay with same approval_id is blocked even with matching source_digest
    stable_src = CurrentScheduleSource(
        world_id="DEMO-WORLD",
        world_kind="PRIMARY",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="rev-fp-v1:" + ("c" * 64),
        source_digest=DIGEST_1,
    )
    req_replay = _req(idem="idem-2")
    with pytest.raises(ScheduleActivationRejected, match="APPROVAL_REPLAY_CONFLICT"):
        execute_two_phase_schedule_activation(
            connect=lambda: cast(psycopg.Connection[Any], _IntentConn(intents)),
            facts_port=_port(
                monkeypatch, req=req_replay, source_fn=lambda _c, _w: stable_src
            ),
            request=req_replay,
            principal=_principal(),
            correlation_id="corr-replay",
            writer_factory=_DummyRepo,
            hitl_verifier=hitl,
        )

    # Read-only reconciliation reports stuck CONSUMING intent without deleting or activating
    stuck = reconcile_stuck_consuming_schedule_intents(
        cast(psycopg.Connection[Any], _IntentConn(intents)), now=NOW, grace_seconds=60
    )
    assert len(stuck) == 1
    assert stuck[0]["classification"] == "BURNED_OR_STUCK_CONSUMING"
    assert intents["idem-1"]["status"] == "CONSUMING"
