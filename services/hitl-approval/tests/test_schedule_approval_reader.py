from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from hitl_approval import api

ROLE = "MANUFACTURING_OPERATIONS"
CLIENT = "cap-core-schedule-activation-facts-reader"
SCOPE = "hitl:approval:read"
REQUEST_ID = "00000000-0000-4000-8000-000000000041"
DECISION_ID = "00000000-0000-4000-8000-000000000042"


class _Principal:
    def __init__(
        self, client_id: str = CLIENT, scopes: frozenset[str] = frozenset({SCOPE})
    ) -> None:
        self.client_id = client_id
        self.scopes = scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise api.ServiceAuthError("SCOPE_REQUIRED")


class _Verifier:
    def __init__(self, principal: _Principal) -> None:
        self.principal = principal

    def verify(self, token: str) -> _Principal:
        if token != "schedule-reader-token":
            raise api.ServiceAuthError("INVALID_TOKEN")
        return self.principal


class _Rows:
    def __init__(
        self, rows: list[tuple[object, ...]], one: tuple[object, ...] | None = None
    ) -> None:
        self.rows = rows
        self.one = one

    def __aiter__(self) -> Any:
        async def iterate():
            for row in self.rows:
                yield row

        return iterate()

    async def fetchone(self) -> tuple[object, ...] | None:
        return self.one


def _fixtures() -> tuple[tuple[object, ...], dict[str, object], datetime]:
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=10)
    binding: dict[str, object] = {
        "action_type": "ActivateSchedule@v1",
        "action_proposal_id": "proposal-7",
        "proposal_revision": "proposal-rev-7",
        "schedule_candidate_id": "schedule-7",
        "target_revision": "schedule-rev-7",
        "world_id": "world-primary",
        "run_id": "run-7",
        "branch_id": "PRIMARY",
        "policy_version": "policy-rev-7",
        "expires_at": expires.isoformat().replace("+00:00", "Z"),
        "authority": {
            "policy_version": "policy-rev-7",
            "required_approval_count": 1,
            "required_approver_roles": [ROLE],
            "dual_approval_required": False,
        },
    }
    row: tuple[object, ...] = (
        REQUEST_ID,
        "initiator-1",
        "assertion-jti",
        "request-key",
        binding,
        {},
        "a" * 64,
        "b" * 64,
        now - timedelta(minutes=1),
        expires,
    )
    record: dict[str, object] = {
        "approval_record_id": DECISION_ID,
        "approval_request_id": REQUEST_ID,
        "decision": "APPROVED",
        "decision_reason": "Approved for the exact schedule binding",
        "actor": {
            "principal_id": "approver-1",
            "actor_type": "HUMAN",
            "role": ROLE,
        },
        "policy": {"version": "policy-rev-7"},
        "revision_binding": {"sha256": "a" * 64},
        "timestamps": {"decided_at": now.isoformat()},
    }
    return row, record, expires


def _app(
    monkeypatch: pytest.MonkeyPatch,
    principal: _Principal,
    *,
    consumed: bool = False,
    requester_id: str = "initiator-1",
    decision_records: list[tuple[object, ...]] | None = None,
):
    request_row, record, expires = _fixtures()
    request_row = (*request_row[:1], requester_id, *request_row[2:])
    persisted_decisions = (
        [(record, "decision-key")] if decision_records is None else decision_records
    )

    class _Store:
        def __init__(self, _connection: object) -> None:
            pass

        async def get(self, request_id: str) -> tuple[object, ...] | None:
            return request_row if request_id == REQUEST_ID else None

    class _Connection:
        async def execute(self, statement: str, _params: object) -> _Rows:
            if "audit.approval_records" in statement:
                return _Rows(persisted_decisions)
            return _Rows([], one=(1,) if consumed else None)

    connection_value = _Connection()

    @asynccontextmanager
    async def fake_approval_connection(_database_url: str):
        yield connection_value

    monkeypatch.setattr(api, "PostgresApprovalRequestStore", _Store)
    monkeypatch.setattr(api, "approval_connection", fake_approval_connection)
    app = api.create_app(
        service_verifier=_Verifier(principal),  # type: ignore[arg-type]
        core_schedule_facts_verifier=_Verifier(principal),  # type: ignore[arg-type]
        actor_verifier=object(),  # type: ignore[arg-type]
        database_url="postgresql://unused",
        contract_root=Path(__file__).parents[3] / "packages/approval-audit/contracts",
    )
    return app, expires


def _get(app: object, expires: datetime, **overrides: str):
    async def send():
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(
            transport=transport, base_url="http://hitl"
        ) as client:
            params = {
                "proposal_id": "proposal-7",
                "proposal_revision": "proposal-rev-7",
                "schedule_id": "schedule-7",
                "schedule_revision": "schedule-rev-7",
                "world_id": "world-primary",
                "run_id": "run-7",
                "branch_id": "PRIMARY",
                "policy_revision": "policy-rev-7",
                "expires_at": expires.isoformat(),
                **overrides,
            }
            return await client.get(
                f"/internal/v1/schedule-approval-decision-facts/{REQUEST_ID}",
                params=params,
                headers={"Authorization": "Bearer schedule-reader-token"},
            )

    return asyncio.run(send())


def test_core_reader_gets_one_exact_persisted_human_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, expires = _app(monkeypatch, _Principal())
    response = _get(app, expires)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["approval_id"] == REQUEST_ID
    assert payload["status"] == "APPROVED"
    assert payload["approver_role"] == ROLE
    assert payload["authenticated"] is True
    assert payload["human"] is True


@pytest.mark.parametrize(
    ("principal", "expected_status"),
    [
        (_Principal(client_id="cap-operations-bff"), 401),
        (_Principal(scopes=frozenset({SCOPE, "hitl:approval:decide"})), 403),
    ],
)
def test_core_reader_rejects_other_identity_or_extra_scope(
    monkeypatch: pytest.MonkeyPatch, principal: _Principal, expected_status: int
) -> None:
    app, expires = _app(monkeypatch, principal)
    response = _get(app, expires)
    assert response.status_code == expected_status


def test_core_reader_rejects_mismatched_schedule_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, expires = _app(monkeypatch, _Principal())
    response = _get(app, expires, schedule_revision="stale-revision")
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("proposal_revision", "stale-proposal-revision"),
        ("world_id", "world-other"),
        ("expires_at", "2030-01-01T00:00:00+00:00"),
    ],
)
def test_core_reader_rejects_other_exact_binding_fields(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    app, expires = _app(monkeypatch, _Principal())
    response = _get(app, expires, **{field: value})
    assert response.status_code == 404


@pytest.mark.parametrize("case", ["consumed", "missing", "duplicate", "self-approval"])
def test_core_reader_rejects_consumed_missing_duplicate_or_self_approval(
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    consumed = case == "consumed"
    requester_id = "approver-1" if case == "self-approval" else "initiator-1"
    decision_records = None
    if case == "missing":
        decision_records = []
    elif case == "duplicate":
        record = _fixtures()[1]
        decision_records = [(record, "decision-key"), (record, "decision-key-2")]
    app, expires = _app(
        monkeypatch,
        _Principal(),
        consumed=consumed,
        decision_records=decision_records,
        requester_id=requester_id,
    )
    response = _get(app, expires)
    assert response.status_code == 409
