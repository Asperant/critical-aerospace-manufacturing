"""WP-SEC-002 / TEST-SEC-SVCID (definition part): who holds which credential.

`stack.sh env` generates a fresh credential set and the per-service state files in
a temporary directory; every Compose service's files are then compared with the
identity matrix in `service_identities.json`. No Docker needed.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import yaml

HERE = Path(__file__).resolve().parents[1]
SERVICES: dict[str, Any] = yaml.safe_load((HERE / "compose.yaml").read_text("utf-8"))[
    "services"
]
MATRIX: dict[str, Any] = json.loads(
    (HERE / "service_identities.json").read_text("utf-8")
)
STATE = "${CAP_PLATFORM_STATE_DIR:-${HOME}/.local/state/cap-platform}/"


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    state = tmp_path_factory.mktemp("state")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(state),
        "CAP_PLATFORM_STATE_DIR": str(state),
    }
    subprocess.run(
        ["bash", str(HERE / "stack.sh"), "env"],
        env=env,
        check=True,
        capture_output=True,
    )
    secrets = dict(
        line.split("=", 1)
        for line in (state / "credentials.env").read_text("utf-8").splitlines()
        if "=" in line
    )
    return state, secrets


def state_files(service: dict[str, Any]) -> list[str]:
    """Names of the state-directory files Compose hands to a service."""
    names = [
        entry["path"].removeprefix(STATE)
        for entry in service.get("env_file") or []
        if entry["path"].startswith(STATE)
    ]
    for volume in service.get("volumes") or []:
        source = (
            volume.get("source", "")
            if isinstance(volume, dict)
            else str(volume).split(":", 1)[0]
        )
        if source.startswith(STATE):
            names.append(source.removeprefix(STATE))
    return names


def held(name: str, state: Path, secrets: dict[str, str]) -> tuple[set[str], list[str]]:
    files = state_files(SERVICES[name])
    text = "".join(
        (state / f).read_text("utf-8") for f in files if (state / f).is_file()
    )
    return {var for var, value in secrets.items() if value in text}, files


def test_the_matrix_covers_every_service_exactly() -> None:
    assert set(MATRIX["services"]) == set(SERVICES)


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_each_service_holds_exactly_its_declared_secrets(
    name: str, generated: tuple[Path, dict[str, str]]
) -> None:
    state, secrets = generated
    found, files = held(name, state, secrets)
    missing = [f for f in files if not (state / f).is_file()]
    assert not missing, f"{name}: state files not generated: {missing}"
    assert found == set(MATRIX["services"][name]["secrets"]), name


def test_matrix_names_only_generated_secrets(
    generated: tuple[Path, dict[str, str]],
) -> None:
    _, secrets = generated
    declared = {s for svc in MATRIX["services"].values() for s in svc["secrets"]}
    assert declared <= set(secrets)
    assert set(MATRIX["super_credentials"]) <= set(secrets)


def test_no_long_running_client_holds_a_super_credential() -> None:
    """FR-SEC-002: no universal super-credential outside bootstrap jobs and its server."""
    for name, entry in MATRIX["services"].items():
        one_shot = SERVICES[name].get("restart") == "no"
        server = set(MATRIX["server_secrets"].get(name, []))
        leaked = set(entry["secrets"]) & set(MATRIX["super_credentials"]) - server
        assert one_shot or not leaked, f"{name} keeps {sorted(leaked)} while running"


def test_postgres_clients_use_their_own_roles() -> None:
    temporal_sql = SERVICES["temporal-schema"]["environment"]
    assert temporal_sql["SQL_USER"] == "cap_temporal"
    assert SERVICES["temporal"]["environment"]["POSTGRES_USER"] == "cap_temporal"
    script = (HERE / "stack.sh").read_text("utf-8")
    (uri,) = re.findall(r"MLFLOW_BACKEND_STORE_URI=postgresql://([a-z_]+):", script)
    assert uri == "cap_mlflow"


def test_every_anonymous_data_plane_is_a_declared_gap() -> None:
    open_planes = {
        n
        for n, e in MATRIX["services"].items()
        if "anonymous" in " ".join(e["identities"])
    }
    assert "nats" not in MATRIX["anonymous"], "NATS has per-service users"
    assert all(reason for reason in MATRIX["anonymous"].values())
    assert set(MATRIX["anonymous"]) <= set(SERVICES)
    assert all(
        any(plane in ident for plane in MATRIX["anonymous"])
        for name in open_planes
        for ident in MATRIX["services"][name]["identities"]
        if "anonymous" in ident
    )


# --------------------------------------------- REAL (after `stack.sh up full`) ---

SERVICE_DATABASES = {
    "cap_temporal": {"temporal", "temporal_visibility"},
    "cap_mlflow": {"mlflow"},
}


def _dsn(database: str | None = None, **parts: str) -> str:
    from urllib.parse import urlparse, urlunparse

    value = os.environ.get("CAP_PG_DSN")
    if not value:
        pytest.fail(
            "CAP_PG_DSN is not set: run infra/compose/stack.sh up and export its env"
        )
    url = urlparse(value)
    netloc = url.netloc
    if "user" in parts:
        host = netloc.rsplit("@", 1)[1]
        auth = parts["user"] + (
            f":{parts['password']}" if parts.get("password") else ""
        )
        netloc = f"{auth}@{host}"
    path = f"/{database}" if database else url.path
    return urlunparse(url._replace(netloc=netloc, path=path))


@pytest.mark.integration
def test_service_roles_are_unprivileged_owners_of_only_their_databases() -> None:
    import psycopg

    with psycopg.connect(_dsn(), connect_timeout=10) as conn:
        for role, databases in SERVICE_DATABASES.items():
            row = conn.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls"
                " FROM pg_roles WHERE rolname = %s",
                (role,),
            ).fetchone()
            assert row == (False, False, False, False, False), (role, row)
            owned = {
                r[0]
                for r in conn.execute(
                    "SELECT datname FROM pg_database WHERE datdba = %s::regrole",
                    (role,),
                )
            }
            assert owned == databases, role
        for databases in SERVICE_DATABASES.values():
            for database in databases:
                public, temporal, mlflow = conn.execute(
                    "SELECT has_database_privilege('public', %(d)s, 'CONNECT'),"
                    " has_database_privilege('cap_temporal', %(d)s, 'CONNECT'),"
                    " has_database_privilege('cap_mlflow', %(d)s, 'CONNECT')",
                    {"d": database},
                ).fetchone() or (None, None, None)
                assert public is False, database
                assert temporal is (database in SERVICE_DATABASES["cap_temporal"])
                assert mlflow is (database in SERVICE_DATABASES["cap_mlflow"])
        # Neither service role can touch the canonical tables in the `cap` database.
        reachable = conn.execute(
            "SELECT r, c.oid::regclass::text FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace,"
            " unnest(ARRAY['cap_temporal', 'cap_mlflow']) AS r"
            " WHERE c.relkind IN ('r', 'p', 'v', 'm')"
            " AND n.nspname NOT IN ('pg_catalog', 'information_schema')"
            " AND has_table_privilege(r, c.oid, 'SELECT,INSERT,UPDATE,DELETE')"
        ).fetchall()
        assert reachable == []


@pytest.mark.integration
def test_ai_agent_run_roles_are_separate_and_least_privileged() -> None:
    import psycopg

    with psycopg.connect(_dsn(), connect_timeout=10) as conn:
        for role in ("cap_ai_migrator", "cap_ai_runtime"):
            attrs = conn.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication,"
                " rolbypassrls, rolinherit FROM pg_roles WHERE rolname = %s",
                (role,),
            ).fetchone()
            assert attrs == (False, False, False, False, False, False), (role, attrs)
        schema_owner, table_owner = conn.execute(
            "SELECT n.nspowner::regrole::text, c.relowner::regrole::text"
            " FROM pg_namespace n JOIN pg_class c ON c.relnamespace = n.oid"
            " WHERE n.nspname = 'ai_intelligence' AND c.relname = 'agent_runs'"
        ).fetchone() or (None, None)
        assert (schema_owner, table_owner) == ("cap_ai_migrator", "cap_ai_migrator")
        assert conn.execute(
            "SELECT has_database_privilege('cap_ai_migrator', 'cap', 'CREATE'),"
            " has_database_privilege('cap_ai_runtime', 'cap', 'CREATE')"
        ).fetchone() == (True, False)
        assert conn.execute(
            "SELECT has_schema_privilege('cap_ai_runtime', 'ai_intelligence', 'USAGE'),"
            " has_schema_privilege('cap_ai_runtime', 'ai_intelligence', 'CREATE'),"
            " has_schema_privilege('cap_core_runtime', 'ai_intelligence', 'USAGE')"
        ).fetchone() == (True, False, False)
        assert conn.execute(
            "SELECT has_table_privilege('cap_ai_runtime', 'ai_intelligence.agent_runs', 'SELECT'),"
            " has_table_privilege('cap_ai_runtime', 'ai_intelligence.agent_runs', 'INSERT'),"
            " has_table_privilege('cap_ai_runtime', 'ai_intelligence.agent_runs', 'UPDATE'),"
            " has_table_privilege('cap_ai_runtime', 'ai_intelligence.agent_runs', 'DELETE'),"
            " has_table_privilege('cap_core_runtime', 'ai_intelligence.agent_runs', 'SELECT')"
        ).fetchone() == (True, True, True, False, False)
        assert conn.execute(
            "SELECT pg_has_role('cap_ai_migrator', 'cap_ai_runtime', 'MEMBER'),"
            " pg_has_role('cap_ai_runtime', 'cap_ai_migrator', 'MEMBER')"
        ).fetchone() == (False, False)


@pytest.mark.integration
def test_ai_container_uses_the_dedicated_runtime_database_role() -> None:
    code = (
        "import asyncio, os; from urllib.parse import urlparse; "
        "from cap_agent_run_store.postgres import PostgresAgentRunStore; "
        "url = os.environ['CAP_AI_DATABASE_URL']; "
        "assert urlparse(url).username == 'cap_ai_runtime'; "
        "asyncio.run(PostgresAgentRunStore(url).check())"
    )
    subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(HERE / "compose.yaml"),
            "exec",
            "-T",
            "ai-intelligence",
            "python",
            "-c",
            code,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.integration
@pytest.mark.parametrize("database", ["temporal", "temporal_visibility", "mlflow"])
def test_nothing_in_a_service_database_is_left_to_the_superuser(database: str) -> None:
    import psycopg

    with psycopg.connect(_dsn(database), connect_timeout=10) as conn:
        left = conn.execute(
            "SELECT c.oid::regclass::text FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE c.relowner = 'cap'::regrole AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')"
            " AND n.nspname NOT IN ('pg_catalog', 'information_schema')"
            " AND n.nspname NOT LIKE 'pg\\_%'"
        ).fetchall()
        tables = conn.execute(
            "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
        ).fetchone()
    assert left == []
    assert tables and tables[0] > 0, f"{database}: no schema at all"


@pytest.mark.integration
def test_running_services_connect_with_their_own_roles() -> None:
    import psycopg

    mlflow = os.environ.get("CAP_MLFLOW_URL")
    if not mlflow:
        pytest.fail("CAP_MLFLOW_URL is not set")
    # Any tracking call makes the server open its backend connection.
    request = urllib.request.Request(
        f"{mlflow}/api/2.0/mlflow/experiments/search",
        data=b'{"max_results": 1}',
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200
    with psycopg.connect(_dsn(), connect_timeout=10) as conn:
        users = {
            (r[0], r[1])
            for r in conn.execute(
                "SELECT datname, usename FROM pg_stat_activity"
                " WHERE datname IN ('temporal', 'temporal_visibility', 'mlflow')"
                " AND pid <> pg_backend_pid()"
            )
        }
    assert {d for d, _ in users} >= {"temporal", "temporal_visibility"}, users
    assert {u for _, u in users} <= {"cap_temporal", "cap_mlflow"}, users
    assert ("mlflow", "cap_mlflow") in users, users


@pytest.mark.integration
@pytest.mark.parametrize(
    "parts",
    [
        {"user": "cap"},  # no password
        {"user": "cap", "password": "not-the-password"},
        {"user": "cap_temporal", "password": "not-the-password"},
        {"user": "cap_mlflow"},
    ],
    ids=[
        "superuser-anonymous",
        "superuser-wrong",
        "temporal-wrong",
        "mlflow-anonymous",
    ],
)
def test_postgres_rejects_unauthenticated_logins(parts: dict[str, str]) -> None:
    import psycopg

    env_password = os.environ.pop("PGPASSWORD", None)
    try:
        with pytest.raises(psycopg.OperationalError, match="password"):
            psycopg.connect(
                _dsn(**parts), connect_timeout=10, passfile="/nonexistent"
            ).close()
    finally:
        if env_password is not None:
            os.environ["PGPASSWORD"] = env_password


# ------------------------------------------- REAL NATS (after `stack.sh up full`) ---


def _nats_endpoint() -> tuple[str, str, str]:
    """(host:port, monitor user, monitor password) from `stack.sh env`."""
    from urllib.parse import urlparse

    value = os.environ.get("CAP_NATS_URL")
    if not value:
        pytest.fail(
            "CAP_NATS_URL is not set: run infra/compose/stack.sh up and export its env"
        )
    url = urlparse(value)
    assert (
        url.username and url.password
    ), "host NATS URL must carry the monitor identity"
    return f"{url.hostname}:{url.port}", url.username, url.password


def _state_secret(name: str) -> str:
    state = Path(
        os.environ.get("CAP_PLATFORM_STATE_DIR", "~/.local/state/cap-platform")
    ).expanduser()
    for line in (state / "nats.env").read_text("utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == name and value:
            return value
    pytest.fail(f"{name} missing from nats.env")


async def _connect(server: str, errors: list[str], **auth: str) -> Any:
    import nats

    async def on_error(exc: Exception) -> None:
        errors.append(str(exc))

    return await nats.connect(
        f"nats://{server}",
        connect_timeout=5,
        max_reconnect_attempts=0,
        allow_reconnect=False,
        error_cb=on_error,
        **auth,
    )


@pytest.mark.integration
@pytest.mark.parametrize("auth", [{}, {"user": "cap-monitor", "password": "wrong"}])
def test_nats_rejects_anonymous_and_wrong_password(auth: dict[str, str]) -> None:
    import asyncio

    server, _, _ = _nats_endpoint()
    errors: list[str] = []

    async def attempt() -> None:
        nc = await _connect(server, errors, **auth)
        await nc.close()

    with pytest.raises(Exception):  # noqa: B017 - any refusal; the reason is asserted
        asyncio.run(attempt())
    assert any("authorization" in e.lower() for e in errors), errors


@pytest.mark.integration
@pytest.mark.parametrize("who", ["cap-monitor", "cap-twin"])
def test_non_publishers_cannot_inject_core_events(who: str) -> None:
    import asyncio

    server, monitor_user, monitor_password = _nats_endpoint()
    password = (
        monitor_password
        if who == monitor_user
        else _state_secret("CAP_NATS_TWIN_PASSWORD")
    )

    async def attempt() -> tuple[int, int, bool, list[str]]:
        errors: list[str] = []
        nc = await _connect(server, errors, user=who, password=password)
        try:
            js = nc.jetstream()
            before = (
                (await js.stream_info("CAP_EVENTS")).state.messages
                if who == monitor_user
                else -1
            )
            refused = False
            try:
                await js.publish("cap.core.events", b"{}", timeout=2)
            except Exception:  # noqa: BLE001 - no ACK is the expected outcome
                refused = True
            await asyncio.sleep(0.5)
            after = (
                (await js.stream_info("CAP_EVENTS")).state.messages
                if who == monitor_user
                else -1
            )
            return before, after, refused, errors
        finally:
            await nc.close()

    before, after, refused, errors = asyncio.run(attempt())
    assert refused, f"{who} published a Core event"
    assert before == after
    assert any("permissions violation" in e.lower() for e in errors), errors


@pytest.mark.integration
def test_monitor_reads_stream_state() -> None:
    import asyncio

    server, user, password = _nats_endpoint()

    async def read() -> int:
        nc = await _connect(server, [], user=user, password=password)
        try:
            return (await nc.jetstream().stream_info("CAP_EVENTS")).state.messages
        finally:
            await nc.close()

    assert asyncio.run(read()) >= 0
