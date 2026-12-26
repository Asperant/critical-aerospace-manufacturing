from __future__ import annotations

import os
import pwd
import time
from collections.abc import Callable
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from automation.migrate import migrate as migrate_automation
from cap_approval_audit import migrate_approval_database
from cap_event_consumer.migrate import migrate as migrate_consumer
from manufacturing_core.migrate import migrate as migrate_core
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import DictRow, dict_row

DEFAULT_RETRY_ATTEMPTS = 30
DEFAULT_RETRY_DELAY_SECONDS = 1.0
MAX_RETRY_DELAY_SECONDS = 4.0


def _retry_database_startup(
    operation: Callable[[], None],
    *,
    attempts: int = DEFAULT_RETRY_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Run a migration once the target PostgreSQL is accepting connections.

    Compose's health check and PostgreSQL's first-init lifecycle are separate
    events.  A fresh volume can therefore report readiness while the target
    database is still restarting.  Retrying the complete idempotent migration
    keeps that transient condition bounded without hiding a real migration
    failure.
    """
    if attempts < 1:
        raise ValueError("attempts must be positive")
    for attempt in range(1, attempts + 1):
        try:
            operation()
            return
        except psycopg.OperationalError as exc:
            if attempt == attempts:
                raise RuntimeError(
                    f"PostgreSQL did not become migration-ready after {attempts} attempts"
                ) from exc
            delay = min(
                DEFAULT_RETRY_DELAY_SECONDS * (2 ** min(attempt - 1, 2)),
                MAX_RETRY_DELAY_SECONDS,
            )
            print(
                f"migration database not ready; retry {attempt}/{attempts} "
                f"in {delay:g}s",
                flush=True,
            )
            sleep(delay)


def _twin_sql() -> str:
    roots = (
        Path("/app/services/operational-twin/migrations"),
        Path(__file__).resolve().parents[4] / "services/operational-twin/migrations",
    )
    for root in roots:
        migrations = sorted(root.glob("*.sql")) if root.is_dir() else []
        if migrations:
            return "\n".join(path.read_text(encoding="utf-8") for path in migrations)
    raise FileNotFoundError("operational-twin migration SQL is not packaged")


def _simulator_sql() -> str:
    roots = (
        Path("/app/services/manufacturing-simulator/migrations"),
        Path(__file__).resolve().parents[4]
        / "services/manufacturing-simulator/migrations",
    )
    for root in roots:
        migrations = sorted(root.glob("*.sql")) if root.is_dir() else []
        if migrations:
            return "\n".join(path.read_text(encoding="utf-8") for path in migrations)
    raise FileNotFoundError("Simulator migration SQL is not packaged")


def _dsn(prefix: str, *, host: str, database: str, password: str) -> str:
    return (
        f"postgresql://{os.environ[prefix + '_USER']}:{password}@{host}:5432/{database}"
    )


def migrate_twin_state(
    connection: psycopg.Connection[DictRow],
    migration_sql: str,
    migration_role: str,
    runtime_role: str,
) -> None:
    """Install Twin tables and consumer ledger with the production runtime grants."""
    if not migration_role.strip() or not runtime_role.strip():
        raise ValueError("explicit Twin migration and runtime roles are required")
    for statement in migration_sql.split(";\n"):
        if statement.strip():
            connection.execute(sql.SQL(cast(LiteralString, statement)))
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA twin TO {}").format(sql.Identifier(runtime_role))
    )
    for table in (
        "projection_entity",
        "applied_event",
        "projection_revision",
        "facility_snapshot",
    ):
        connection.execute(
            sql.SQL(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE twin.{} TO {}"
            ).format(sql.Identifier(table), sql.Identifier(runtime_role))
        )
    connection.execute(
        sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE twin.{} TO {}").format(
            sql.Identifier("projection_gap"), sql.Identifier(runtime_role)
        )
    )
    connection.execute(
        sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE twin.{} TO {}").format(
            sql.Identifier("rebuild_state"), sql.Identifier(runtime_role)
        )
    )
    connection.execute(
        sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
            sql.Identifier("twin_consumer"), sql.Identifier(migration_role)
        )
    )
    connection.execute("REVOKE ALL ON SCHEMA twin_consumer FROM PUBLIC")
    migrate_consumer(connection, "twin_consumer", runtime_role)


def migrate_simulator_state(
    connection: psycopg.Connection[DictRow],
    migration_sql: str,
    simulator_runtime_role: str,
    core_runtime_role: str,
    twin_runtime_role: str,
) -> None:
    """Install Simulator snapshot storage and narrowly separated read/write grants."""
    if not all(
        role.strip()
        for role in (simulator_runtime_role, core_runtime_role, twin_runtime_role)
    ):
        raise ValueError("explicit Simulator, Core and Twin runtime roles are required")
    for statement in migration_sql.split(";\n"):
        if statement.strip():
            connection.execute(sql.SQL(cast(LiteralString, statement)))
    connection.execute("REVOKE ALL ON SCHEMA simulator FROM PUBLIC")
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA core TO {}").format(
            sql.Identifier(simulator_runtime_role)
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA simulator TO {}").format(
            sql.Identifier(simulator_runtime_role)
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA simulator TO {}").format(
            sql.Identifier(core_runtime_role)
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA simulator TO {}").format(
            sql.Identifier(twin_runtime_role)
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA core TO {}").format(
            sql.Identifier(simulator_runtime_role)
        )
    )
    connection.execute(
        "REVOKE ALL ON TABLE simulator.physical_state_snapshot FROM PUBLIC"
    )
    connection.execute(
        sql.SQL(
            "GRANT SELECT, INSERT ON TABLE simulator.physical_state_snapshot TO {}"
        ).format(sql.Identifier(simulator_runtime_role))
    )
    connection.execute("REVOKE ALL ON TABLE simulator.world_context FROM PUBLIC")
    connection.execute(
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE ON TABLE simulator.world_context TO {}"
        ).format(sql.Identifier(simulator_runtime_role))
    )
    connection.execute(
        sql.SQL("GRANT SELECT ON TABLE simulator.physical_state_snapshot TO {}").format(
            sql.Identifier(core_runtime_role)
        )
    )
    connection.execute(
        sql.SQL("GRANT SELECT ON TABLE simulator.physical_state_snapshot TO {}").format(
            sql.Identifier(twin_runtime_role)
        )
    )
    for table in (
        "lot",
        "production_order",
        "material_hold",
        "manufacturing_route",
        "route_visit",
        "equipment",
        "serialized_component",
    ):
        connection.execute(
            sql.SQL("GRANT SELECT ON TABLE core.{} TO {}").format(
                sql.Identifier(table), sql.Identifier(simulator_runtime_role)
            )
        )


def migrate_automation_state(
    connection: psycopg.Connection[DictRow],
    migration_role: str,
    runtime_role: str,
    *,
    reader_role: str | None = None,
) -> None:
    """Create private Automation schema owned by migration_role and apply grants."""
    if not migration_role.strip() or not runtime_role.strip():
        raise ValueError("explicit Automation migration and runtime roles are required")
    connection.execute(
        sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
            sql.Identifier("automation"), sql.Identifier(migration_role)
        )
    )
    connection.execute("REVOKE ALL ON SCHEMA automation FROM PUBLIC")
    migrate_automation(
        connection,
        runtime_role,
        reader_role=reader_role,
    )


def _run_once() -> None:
    host = os.environ.get("CAP_PG_HOST", "postgres")
    database = os.environ.get("CAP_PG_DATABASE", "cap")
    admin_dsn = os.environ["CAP_PG_ADMIN_DSN"]
    migrator = os.environ.get("CAP_MIGRATION_ROLE", "cap_migrator")
    core_runtime = os.environ.get("CAP_CORE_RUNTIME_ROLE", "cap_core_runtime")
    twin_runtime = os.environ.get("CAP_TWIN_RUNTIME_ROLE", "cap_twin_runtime")
    simulator_runtime = os.environ.get(
        "CAP_SIMULATOR_RUNTIME_ROLE", "cap_simulator_runtime"
    )
    automation_runtime = os.environ.get(
        "CAP_AUTOMATION_RUNTIME_ROLE", "cap_automation_runtime"
    )
    automation_history_reader = os.environ.get(
        "CAP_AUTOMATION_HISTORY_READER_ROLE", "cap_automation_history_reader"
    )
    approval_audit_reader = os.environ.get(
        "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE",
        "cap_automation_approval_audit_reader",
    )
    # Reject before any role mutation: a shared name would give another identity
    # the approval-audit grants.
    other_roles = (
        migrator,
        core_runtime,
        twin_runtime,
        simulator_runtime,
        automation_runtime,
        automation_history_reader,
    )
    if not all(role.strip() for role in (*other_roles, approval_audit_reader)):
        raise ValueError("explicit non-empty database role names are required")
    # The admin and migration logins are not configured roles above, but sharing
    # a name with either would hand that login's password and grants to the reader.
    # A DSN may omit the user. libpq then takes PGUSER, else the OS account of
    # the effective uid (which the LOGNAME/USER variables do not change).
    admin_user = (
        conninfo_to_dict(admin_dsn).get("user")
        or os.environ.get("PGUSER")
        or pwd.getpwuid(os.geteuid()).pw_name
    )
    login_users = (admin_user, os.environ["CAP_MIGRATION_USER"])
    if approval_audit_reader in (*other_roles, *login_users):
        raise ValueError(
            "the approval-audit reader role must be different from every other role"
        )
    migrator_password = os.environ["CAP_MIGRATION_PASSWORD"]
    core_password = os.environ["CAP_CORE_RUNTIME_PASSWORD"]
    twin_password = os.environ["CAP_TWIN_RUNTIME_PASSWORD"]
    simulator_password = os.environ["CAP_SIMULATOR_RUNTIME_PASSWORD"]
    automation_password = os.environ["CAP_AUTOMATION_RUNTIME_PASSWORD"]
    automation_reader_password = os.environ["CAP_AUTOMATION_HISTORY_READER_PASSWORD"]
    approval_audit_password = os.environ[
        "CAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD"
    ]
    twin_sql = _twin_sql()
    simulator_sql = _simulator_sql()

    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        for role, password in (
            (migrator, migrator_password),
            (core_runtime, core_password),
            (twin_runtime, twin_password),
            (simulator_runtime, simulator_password),
            (automation_runtime, automation_password),
            (automation_history_reader, automation_reader_password),
            (approval_audit_reader, approval_audit_password),
        ):
            exists = connection.execute(
                "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=%s", (role,)
            ).fetchone()
            if exists is None:
                connection.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
            else:
                connection.execute(
                    sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
        connection.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(database), sql.Identifier(migrator)
            )
        )

    migration_dsn = _dsn(
        "CAP_MIGRATION", host=host, database=database, password=migrator_password
    )
    migrate_core(migration_dsn, core_runtime)
    with (
        psycopg.Connection[DictRow].connect(
            migration_dsn, row_factory=dict_row
        ) as connection,
        connection.transaction(),
    ):
        migrate_simulator_state(
            connection, simulator_sql, simulator_runtime, core_runtime, twin_runtime
        )
        migrate_twin_state(connection, twin_sql, migrator, twin_runtime)
        migrate_automation_state(
            connection,
            migrator,
            automation_runtime,
            reader_role=automation_history_reader,
        )
    # CHG-154: only the history worker reads approvals, through its own SELECT-only
    # role. No other demo job creates the audit schema that the grant needs.
    migrate_approval_database(migration_dsn, reader_roles=(approval_audit_reader,))
    Path("/tmp/cap-demo-migrate.done").touch()
    print("demo runtime migrations verified")


def main() -> None:
    attempts = int(
        os.environ.get("CAP_MIGRATION_RETRY_ATTEMPTS", DEFAULT_RETRY_ATTEMPTS)
    )
    _retry_database_startup(_run_once, attempts=attempts)


if __name__ == "__main__":
    main()
