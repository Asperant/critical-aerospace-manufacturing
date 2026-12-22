"""Install the Vision outbox and shared processed-message ledger."""

from __future__ import annotations

from importlib.resources import files
from typing import Any

from cap_event_consumer.migrate import migrate as migrate_consumer
from cap_event_consumer.migrate import migrate_owned_schema
from psycopg import sql

VERSION = "0001_inspection_observation_outbox"
VISION_SCHEMA = "vision"
CONSUMER_SCHEMA = "vision_consumer"


def migrate(
    connection: Any, runtime_role: str, *, reader_role: str | None = None
) -> bool:
    """Stage both migrations in the caller-owned transaction."""
    consumer_changed = migrate_consumer(connection, CONSUMER_SCHEMA, runtime_role)
    source = (
        files("vision_service")
        .joinpath("migrations/0001_inspection_observation_outbox.sql")
        .read_text(encoding="utf-8")
    )
    vision_changed = migrate_owned_schema(
        connection,
        VISION_SCHEMA,
        runtime_role,
        VERSION,
        source,
        "inspection_observation_outbox",
        update_columns=(
            "published_at",
            "attempt_count",
            "claim_token",
            "claimed_until",
        ),
    )
    if reader_role is not None:
        if not reader_role.strip() or reader_role == runtime_role:
            raise ValueError("distinct nonblank Vision reader role required")
        reader = connection.execute(
            "SELECT r.rolname, r.rolsuper, r.rolcreatedb, r.rolcreaterole, "
            "r.rolreplication, r.rolbypassrls, "
            "pg_catalog.pg_has_role(r.rolname, current_user, 'MEMBER') AS member, "
            "pg_catalog.pg_has_role(r.rolname, %s, 'MEMBER') AS runtime_member "
            "FROM pg_catalog.pg_roles AS r WHERE r.rolname = %s",
            (runtime_role, reader_role),
        ).fetchone()
        if reader is None or any(
            reader[name]
            for name in (
                "rolsuper",
                "rolcreatedb",
                "rolcreaterole",
                "rolreplication",
                "rolbypassrls",
                "member",
                "runtime_member",
            )
        ) or reader_role == connection.info.user:
            raise ValueError("restricted Vision reader role required")
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(VISION_SCHEMA), sql.Identifier(reader_role)
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON TABLE {}.{} TO {}").format(
                sql.Identifier(VISION_SCHEMA),
                sql.Identifier("inspection_observation_outbox"),
                sql.Identifier(reader_role),
            )
        )
    return consumer_changed or vision_changed
