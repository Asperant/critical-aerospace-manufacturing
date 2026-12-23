"""Install the Automation workflow-history projection table and least-privilege grants."""

from __future__ import annotations

from importlib.resources import files
from typing import Any

from cap_event_consumer.migrate import migrate_owned_schema

VERSION = "0001_workflow_history_projection"
AUTOMATION_SCHEMA = "automation"
PROJECTION_TABLE = "workflow_history_projection"

WRITER_UPDATE_COLUMNS = (
    "branch_id",
    "branch_binding_source",
    "simulation_run_id",
    "correlation_id",
    "recorded_at",
    "workflow_state",
    "wait_reason",
    "engine_status",
    "observation",
    "end_reason",
    "approval_link",
    "outcome",
    "timeline_length",
    "content_digest",
    "v2_content_digest",
    "projection_payload",
    "updated_at",
)


def _grant_restricted_reader(
    connection: Any, *, writer_role: str, reader_role: str
) -> None:
    if not reader_role.strip() or reader_role == writer_role:
        raise ValueError("distinct nonblank Automation history reader role required")
    reader = connection.execute(
        "SELECT r.rolname, r.rolsuper, r.rolcreatedb, r.rolcreaterole, "
        "r.rolreplication, r.rolbypassrls, "
        "pg_catalog.pg_has_role(r.rolname, current_user, 'MEMBER') AS member, "
        "pg_catalog.pg_has_role(r.rolname, %s, 'MEMBER') AS writer_member "
        "FROM pg_catalog.pg_roles AS r WHERE r.rolname = %s",
        (writer_role, reader_role),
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
                "writer_member",
            )
        )
        or reader_role == connection.info.user
    ):
        raise ValueError("restricted Automation history reader role required")
    usage_grant = connection.execute(
        "SELECT format('GRANT USAGE ON SCHEMA %%I TO %%I', %s::text, %s::text) AS stmt",
        (AUTOMATION_SCHEMA, reader_role),
    ).fetchone()["stmt"]
    select_grant = connection.execute(
        "SELECT format('GRANT SELECT ON TABLE %%I.%%I TO %%I', %s::text, %s::text, %s::text) AS stmt",
        (AUTOMATION_SCHEMA, PROJECTION_TABLE, reader_role),
    ).fetchone()["stmt"]
    connection.execute(usage_grant)
    connection.execute(select_grant)


def migrate(
    connection: Any, writer_role: str, *, reader_role: str | None = None
) -> bool:
    """Apply Automation workflow history schema migration inside caller transaction."""
    source = (
        files("automation")
        .joinpath("migrations/0001_workflow_history_projection.sql")
        .read_text(encoding="utf-8")
    )
    changed = migrate_owned_schema(
        connection,
        AUTOMATION_SCHEMA,
        writer_role,
        VERSION,
        source,
        PROJECTION_TABLE,
        update_columns=WRITER_UPDATE_COLUMNS,
    )
    if reader_role is not None:
        _grant_restricted_reader(
            connection, writer_role=writer_role, reader_role=reader_role
        )
    return changed


__all__ = [
    "AUTOMATION_SCHEMA",
    "PROJECTION_TABLE",
    "VERSION",
    "WRITER_UPDATE_COLUMNS",
    "migrate",
]
