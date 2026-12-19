from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import cast

import pytest
from cap_approval_audit import (
    AppendResult,
    ApprovalRecordConflict,
    PostgresApprovalRecordStore,
)
from cap_approval_audit.store import AsyncPostgresConnection, AsyncPostgresCursor
from test_records import record


class FakeCursor:
    def __init__(self, row: Sequence[object] | None) -> None:
        self.row = row

    async def fetchone(self) -> Sequence[object] | None:
        return self.row


class FakeConnection:
    def __init__(
        self, *, insert_result: object | None, existing_digest: object | None
    ) -> None:
        self.insert_result = insert_result
        self.existing_digest = existing_digest
        self.calls: list[tuple[str, Sequence[object]]] = []

    async def execute(
        self, query: str, params: Sequence[object]
    ) -> AsyncPostgresCursor:
        self.calls.append((query, params))
        if query.lstrip().startswith("INSERT"):
            row = None if self.insert_result is None else (self.insert_result,)
        else:
            row = None if self.existing_digest is None else (self.existing_digest,)
        return FakeCursor(row)


def store(connection: FakeConnection) -> PostgresApprovalRecordStore:
    return PostgresApprovalRecordStore(cast(AsyncPostgresConnection, connection))


def test_store_reports_inserted_record() -> None:
    item = record()
    connection = FakeConnection(
        insert_result=item.approval_record_id, existing_digest=None
    )

    result = asyncio.run(store(connection).append(item))

    assert result is AppendResult.INSERTED
    assert len(connection.calls) == 1
    assert connection.calls[0][1][-1] == item.sha256


def test_store_accepts_identical_retry_without_duplicate_row() -> None:
    item = record()
    connection = FakeConnection(insert_result=None, existing_digest=item.sha256)

    result = asyncio.run(store(connection).append(item))

    assert result is AppendResult.ALREADY_RECORDED
    assert len(connection.calls) == 2


def test_store_rejects_record_id_reuse_with_different_content() -> None:
    connection = FakeConnection(insert_result=None, existing_digest="f" * 64)

    with pytest.raises(ApprovalRecordConflict, match="different immutable contents"):
        asyncio.run(store(connection).append(record()))


def test_store_does_not_claim_success_if_conflict_cannot_be_read_back() -> None:
    connection = FakeConnection(insert_result=None, existing_digest=None)

    with pytest.raises(RuntimeError, match="could not be read back"):
        asyncio.run(store(connection).append(record()))
