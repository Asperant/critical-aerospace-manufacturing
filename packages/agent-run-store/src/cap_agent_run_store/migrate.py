"""Apply the idempotent AgentRun schema through the approved persistence package."""

from __future__ import annotations

import os
from importlib.resources import files
from typing import LiteralString, cast

import psycopg
from psycopg import sql


def migrate(database_url: str) -> None:
    """Apply the packaged AgentRun migration to the configured database."""
    migration = files("cap_agent_run_store").joinpath("migrations/0001_agent_runs.sql")
    trusted_sql = cast(LiteralString, migration.read_text(encoding="utf-8"))
    with psycopg.connect(database_url) as connection:
        connection.execute(sql.SQL(trusted_sql))


def main() -> None:
    migrate(os.environ["CAP_AI_MIGRATION_DATABASE_URL"])
    print("Applied AI AgentRun schema migration")
