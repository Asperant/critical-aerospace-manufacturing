"""WP-AUTO-006 / WP-HITL-005 least-privilege audit reader grant tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from cap_approval_audit.postgres import grant_approval_audit_reader
from psycopg.pq import TransactionStatus


class _Cur:
    def __init__(self, row: object) -> None:
        self._row = row

    def fetchone(self) -> object:
        return self._row


class _Conn:
    def __init__(self, role_row: tuple[object, ...] | None) -> None:
        self.info: Any = SimpleNamespace(transaction_status=TransactionStatus.INTRANS)
        self.role_row = role_row
        self.sql_log: list[str] = []

    def execute(self, stmt: Any, _params: Any = ()) -> _Cur:
        text = str(stmt)
        self.sql_log.append(text)
        if "FROM pg_catalog.pg_roles" in text:
            return _Cur(self.role_row)
        return _Cur(None)


def test_grant_approval_audit_reader_grants_only_usage_and_select() -> None:
    conn = _Conn(("cap_automation_history_reader", False, False, False, False, False))
    grant_approval_audit_reader(cast(Any, conn), "cap_automation_history_reader")
    assert any("GRANT USAGE ON SCHEMA audit" in s for s in conn.sql_log)
    grants = [s for s in conn.sql_log if "GRANT SELECT ON TABLE" in s]
    assert len(grants) == 3
    assert all(
        "INSERT" not in s and "UPDATE" not in s and "DELETE" not in s
        for s in conn.sql_log
    )


def test_grant_approval_audit_reader_rejects_superuser_or_missing_role() -> None:
    super_conn = _Conn(("cap", True, False, False, False, False))
    with pytest.raises(ValueError, match="restricted non-superuser"):
        grant_approval_audit_reader(cast(Any, super_conn), "cap")

    missing_conn = _Conn(None)
    with pytest.raises(ValueError, match="restricted non-superuser"):
        grant_approval_audit_reader(cast(Any, missing_conn), "missing")
