from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from vision_service.migrate import migrate as migrate_vision


def main() -> None:
    host = os.environ.get("CAP_PG_HOST", "postgres")
    database = os.environ.get("CAP_PG_DATABASE", "cap")
    migration_user = os.environ.get("CAP_MIGRATION_USER", "cap_migrator")
    migration_password = os.environ["CAP_MIGRATION_PASSWORD"]
    runtime_role = os.environ.get("CAP_VISION_RUNTIME_ROLE", "cap_vision_runtime")
    reader_role = os.environ.get("CAP_VISION_READER_ROLE", "cap_vision_reader")
    dsn = f"postgresql://{migration_user}:{migration_password}@{host}:5432/{database}"
    with (
        psycopg.Connection[DictRow].connect(dsn, row_factory=dict_row) as connection,
        connection.transaction(),
    ):
        if connection.info.user != migration_user:
            raise RuntimeError("Vision migration connected with an unexpected identity")
        for schema in ("vision", "vision_consumer"):
            connection.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
                    sql.Identifier(schema), sql.Identifier(migration_user)
                )
            )
            connection.execute(
                sql.SQL("ALTER SCHEMA {} OWNER TO {}").format(
                    sql.Identifier(schema), sql.Identifier(migration_user)
                )
            )
            connection.execute(
                sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(
                    sql.Identifier(schema)
                )
            )
        migrate_vision(connection, runtime_role, reader_role=reader_role)
    Path("/tmp/cap-vision-migrate.done").touch()
    print("Vision persistence migration verified")


if __name__ == "__main__":
    main()
