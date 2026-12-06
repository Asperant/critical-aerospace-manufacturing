"""Exercise the four-service PostgreSQL role contract against a real server."""

from __future__ import annotations

import os
import secrets
import uuid

import psycopg
import pytest
from manufacturing_core.role_matrix import (
    SERVICE_SCHEMAS,
    SchemaRoleBinding,
    apply_role_matrix,
)
from psycopg import sql
from psycopg.conninfo import make_conninfo

pytestmark = pytest.mark.integration


def test_role_matrix_grants_only_service_local_select_and_insert() -> None:
    """Real PostgreSQL enforces distinct owner/runtime roles for all schemas."""
    admin_dsn = os.environ.get("CI_PG_DSN")
    if not admin_dsn or os.environ.get("CORE_TEST_DISPOSABLE") != "1":
        pytest.fail("real disposable CI PostgreSQL DSN and explicit opt-in required")

    database_name = "core_test_roles_" + uuid.uuid4().hex[:12]
    bindings = {
        schema: SchemaRoleBinding(
            schema=schema,
            owner_role=f"{database_name}_{schema}_owner",
            runtime_role=f"{database_name}_{schema}_runtime",
        )
        for schema in SERVICE_SCHEMAS
    }
    runtime_passwords = {
        binding.runtime_role: secrets.token_urlsafe(32) for binding in bindings.values()
    }
    created_roles: list[str] = []
    database_created = False

    with psycopg.connect(admin_dsn, autocommit=True) as server_admin:
        try:
            for binding in bindings.values():
                server_admin.execute(
                    sql.SQL(
                        "CREATE ROLE {} NOLOGIN NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                    ).format(sql.Identifier(binding.owner_role))
                )
                created_roles.append(binding.owner_role)
                server_admin.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER "
                        "NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION "
                        "NOBYPASSRLS"
                    ).format(
                        sql.Identifier(binding.runtime_role),
                        sql.Literal(runtime_passwords[binding.runtime_role]),
                    )
                )
                created_roles.append(binding.runtime_role)

            server_admin.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
            )
            database_created = True
            database_admin_dsn = make_conninfo(admin_dsn, dbname=database_name)

            with psycopg.connect(database_admin_dsn) as database_admin:
                for binding in bindings.values():
                    database_admin.execute(
                        sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                            sql.Identifier(binding.schema),
                            sql.Identifier(binding.owner_role),
                        )
                    )

                apply_role_matrix(database_admin, bindings)

                for binding in bindings.values():
                    database_admin.execute(
                        sql.SQL("SET ROLE {}").format(
                            sql.Identifier(binding.owner_role)
                        )
                    )
                    database_admin.execute(
                        sql.SQL(
                            "CREATE TABLE {}.contract_probe (value text NOT NULL)"
                        ).format(sql.Identifier(binding.schema))
                    )
                    database_admin.execute(
                        sql.SQL(
                            "INSERT INTO {}.contract_probe (value) VALUES (%s)"
                        ).format(sql.Identifier(binding.schema)),
                        (f"seed-{binding.schema}",),
                    )
                    database_admin.execute("RESET ROLE")

            for schema, binding in bindings.items():
                runtime_dsn = make_conninfo(
                    admin_dsn,
                    dbname=database_name,
                    user=binding.runtime_role,
                    password=runtime_passwords[binding.runtime_role],
                )
                with psycopg.connect(runtime_dsn, autocommit=True) as runtime:
                    current_user = runtime.execute("SELECT current_user").fetchone()
                    assert current_user is not None
                    assert current_user[0] == binding.runtime_role
                    assert runtime.execute(
                        sql.SQL("SELECT value FROM {}.contract_probe").format(
                            sql.Identifier(schema)
                        )
                    ).fetchone() == (f"seed-{schema}",)
                    runtime.execute(
                        sql.SQL(
                            "INSERT INTO {}.contract_probe (value) VALUES (%s)"
                        ).format(sql.Identifier(schema)),
                        (f"insert-{schema}",),
                    )
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        runtime.execute(
                            sql.SQL("UPDATE {}.contract_probe SET value = %s").format(
                                sql.Identifier(schema)
                            ),
                            (f"update-{schema}",),
                        )

                    for foreign_schema in SERVICE_SCHEMAS:
                        if foreign_schema == schema:
                            continue
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            runtime.execute(
                                sql.SQL("SELECT value FROM {}.contract_probe").format(
                                    sql.Identifier(foreign_schema)
                                )
                            )
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            runtime.execute(
                                sql.SQL(
                                    "INSERT INTO {}.contract_probe (value) VALUES (%s)"
                                ).format(sql.Identifier(foreign_schema)),
                                (f"cross-schema-{schema}-to-{foreign_schema}",),
                            )
        finally:
            if database_created:
                server_admin.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(database_name)
                    )
                )
            for role_name in reversed(created_roles):
                server_admin.execute(
                    sql.SQL("DROP ROLE {}").format(sql.Identifier(role_name))
                )
