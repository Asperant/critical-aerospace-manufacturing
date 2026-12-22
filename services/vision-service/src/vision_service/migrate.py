"""Install the Vision outbox and shared processed-message ledger."""

from __future__ import annotations

from collections.abc import Mapping
from importlib.resources import files
from typing import Any, cast

from cap_event_consumer.migrate import migrate as migrate_consumer
from cap_event_consumer.migrate import migrate_owned_schema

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
        if (
            reader is None
            or any(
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
            )
            or reader_role == connection.info.user
        ):
            raise ValueError("restricted Vision reader role required")
        usage_row = connection.execute(
            "SELECT format('GRANT USAGE ON SCHEMA %%I TO %%I', %s::text, %s::text) AS grant_sql",
            (VISION_SCHEMA, reader_role),
        ).fetchone()
        select_row = connection.execute(
            "SELECT format('GRANT SELECT ON TABLE %%I.%%I TO %%I', %s::text, %s::text, %s::text) AS grant_sql",
            (VISION_SCHEMA, "inspection_observation_outbox", reader_role),
        ).fetchone()
        usage_grant = str(
            cast(Mapping[str, Any], usage_row)["grant_sql"]
            if isinstance(usage_row, Mapping)
            else usage_row[0]
        )
        select_grant = str(
            cast(Mapping[str, Any], select_row)["grant_sql"]
            if isinstance(select_row, Mapping)
            else select_row[0]
        )
        connection.execute(usage_grant)
        connection.execute(select_grant)
    return consumer_changed or vision_changed
