"""Apply the AI AgentRun schema with an explicitly configured migration URL."""

from __future__ import annotations

import os
from importlib.resources import files
from typing import LiteralString, cast

import psycopg
from psycopg import sql


def migrate(database_url: str) -> None:
    """Apply the idempotent AgentRun migration."""
    migration = files("ai_intelligence").joinpath("migrations/0001_agent_runs.sql")
    with psycopg.connect(database_url) as connection:
        trusted_sql = cast(LiteralString, migration.read_text(encoding="utf-8"))
        connection.execute(sql.SQL(trusted_sql))


if __name__ == "__main__":
    migrate(os.environ["CAP_AI_MIGRATION_DATABASE_URL"])
    print("Applied AI AgentRun schema migration")
