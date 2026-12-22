"""PostgreSQL adapter for the approval-audit package's durable records."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Protocol

import psycopg


class ApprovalCursor(Protocol):
    async def fetchone(self) -> Sequence[object] | None: ...


class ApprovalTransaction(Protocol):
    async def __aenter__(self) -> object: ...
    async def __aexit__(
        self, exc_type: object, exc: object, traceback: object
    ) -> bool | None: ...


class ApprovalConnection(Protocol):
    def transaction(self) -> ApprovalTransaction: ...
    async def execute(
        self, query: str, params: Sequence[object] = ()
    ) -> ApprovalCursor: ...


@asynccontextmanager
async def approval_connection(database_url: str) -> AsyncIterator[ApprovalConnection]:
    """Open one domain-owned connection without exposing a driver to services."""
    if not database_url.strip():
        raise ValueError("approval database URL is required")
    async with await psycopg.AsyncConnection.connect(database_url) as connection:
        yield connection


async def check_approval_database(database_url: str) -> None:
    async with approval_connection(database_url) as connection:
        await connection.execute("SELECT 1")


def migrate_approval_database(database_url: str) -> tuple[str, ...]:
    """Apply packaged, idempotent schema migrations using the migration identity."""
    if not database_url.strip():
        raise ValueError("approval migration database URL is required")
    root = files("cap_approval_audit").joinpath("migrations")
    migrations = tuple(
        sorted(item for item in root.iterdir() if item.name.endswith(".sql"))
    )
    if not migrations:
        raise RuntimeError("no HITL schema migrations are packaged")
    applied: list[str] = []
    with psycopg.connect(database_url) as connection:
        for migration in migrations:
            connection.execute(migration.read_text(encoding="utf-8"))
            applied.append(migration.name)
    return tuple(applied)
