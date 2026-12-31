"""WP-SEC-007 / FR-SEC-010 / TEST-SEC-ORACLE-NEG, AV-SCEN-11: Oracle access denial.

02 "Oracle / Evaluator Architecture": the evaluator plane has its own identities
and no operational service is ever issued Oracle-scoped credentials. On the
Compose platform the plane is a PostgreSQL database (`oracle`, role `cap_oracle`),
an S3 bucket (`cap-oracle-eval`, identity `cap-oracle-evaluator`) and the NATS
subject space `cap.oracle.>` (user `cap-evaluator`). Their credentials are written
only to the host's `evaluator.env`.

The static part regenerates the state files (no Docker). The REAL part runs after
`stack.sh up full` and tries the Oracle store with every operational identity:
each attempt must be refused by the data plane itself, while the evaluator
identity succeeds (positive control).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from test_service_identities import MATRIX, SERVICES, STATE, generated, held

__all__ = ["generated"]  # the shared module-scoped fixture

EVALUATOR_SECRETS = {
    "CAP_ORACLE_DB_PASSWORD",
    "CAP_S3_ORACLE_SECRET",
    "CAP_NATS_EVALUATOR_PASSWORD",
}
# Data planes validating the evaluator identities, and the one-shot provisioning job.
VALIDATORS = {
    "postgres-identities": {"CAP_ORACLE_DB_PASSWORD"},
    "seaweedfs": {"CAP_S3_ORACLE_SECRET"},
    "nats": {"CAP_NATS_EVALUATOR_PASSWORD"},
}
ORACLE_BUCKET = "cap-oracle-eval"
ORACLE_SUBJECT = "cap.oracle.ground-truth"


def test_the_matrix_declares_the_evaluator_plane() -> None:
    plane = MATRIX["evaluator_plane"]
    assert set(plane["secrets"]) == EVALUATOR_SECRETS
    assert plane["host_file"] == "evaluator.env"


def test_no_operational_service_holds_an_evaluator_credential(
    generated: tuple[Path, dict[str, str]],
) -> None:
    state, secrets = generated
    assert set(secrets) >= EVALUATOR_SECRETS
    for name in SERVICES:
        holds, _ = held(name, state, secrets)
        assert holds & EVALUATOR_SECRETS == VALIDATORS.get(name, set()), name


def test_no_service_is_handed_the_evaluator_file() -> None:
    for name, service in SERVICES.items():
        paths = [entry["path"] for entry in service.get("env_file") or []]
        paths += [
            v.get("source", "") if isinstance(v, dict) else str(v)
            for v in service.get("volumes") or []
        ]
        assert not any("evaluator" in path for path in paths), name


def test_evaluator_file_holds_only_evaluator_identities(
    generated: tuple[Path, dict[str, str]],
) -> None:
    state, secrets = generated
    text = (state / "evaluator.env").read_text("utf-8")
    assert {var for var, value in secrets.items() if value in text} == EVALUATOR_SECRETS
    assert oct((state / "evaluator.env").stat().st_mode & 0o777) == "0o600"
    assert STATE  # the state dir convention the matrix test also uses


# ------------------------------------------------- REAL (after `stack.sh up full`) ---


def _state() -> Path:
    return Path(
        os.environ.get("CAP_PLATFORM_STATE_DIR", "~/.local/state/cap-platform")
    ).expanduser()


def _env_file(name: str) -> dict[str, str]:
    path = _state() / name
    if not path.is_file():
        pytest.fail(f"{path} missing: run infra/compose/stack.sh up full")
    return dict(
        line.split("=", 1)
        for line in path.read_text("utf-8").splitlines()
        if "=" in line
    )


def _admin_dsn(database: str) -> str:
    value = os.environ.get("CAP_PG_DSN")
    if not value:
        pytest.fail(
            "CAP_PG_DSN is not set: run infra/compose/stack.sh up and export its env"
        )
    return urlparse(value)._replace(path=f"/{database}").geturl()


def _role_dsn(user: str, password: str, database: str = "oracle") -> str:
    url = urlparse(_admin_dsn(database))
    host = url.netloc.rsplit("@", 1)[1]
    return url._replace(netloc=f"{user}:{password}@{host}").geturl()


# Every operational PostgreSQL login of the platform and the credential it uses.
OPERATIONAL_PG = {
    "cap_temporal": "CAP_TEMPORAL_DB_PASSWORD",
    "cap_mlflow": "CAP_MLFLOW_DB_PASSWORD",
    "cap_migrator": "CAP_MIGRATION_PASSWORD",
    "cap_vision_runtime": "CAP_VISION_RUNTIME_PASSWORD",
    "cap_vision_reader": "CAP_VISION_READER_PASSWORD",
    "cap_automation_runtime": "CAP_AUTOMATION_RUNTIME_PASSWORD",
    "cap_automation_history_reader": "CAP_AUTOMATION_HISTORY_READER_PASSWORD",
    "cap_rag_migrator": "CAP_RAG_MIGRATION_PASSWORD",
    "cap_rag_runtime": "CAP_RAG_RUNTIME_PASSWORD",
    "cap_ai_migrator": "CAP_AI_MIGRATION_PASSWORD",
    "cap_ai_runtime": "CAP_AI_RUNTIME_PASSWORD",
    "cap_hitl_migrator": "CAP_HITL_MIGRATION_PASSWORD",
    "cap_hitl_runtime": "CAP_HITL_RUNTIME_PASSWORD",
    "cap_scheduler_migrator": "CAP_SCHEDULER_MIGRATION_PASSWORD",
    "cap_scheduler_runtime": "CAP_SCHEDULER_RUNTIME_PASSWORD",
    # Created by demo-migrate (tools/demo-runtime cap_demo_runtime.migrate).
    "cap_core_runtime": "CAP_CORE_RUNTIME_PASSWORD",
    "cap_twin_runtime": "CAP_TWIN_RUNTIME_PASSWORD",
    "cap_simulator_runtime": "CAP_SIMULATOR_RUNTIME_PASSWORD",
}


def test_every_provisioned_database_role_is_probed() -> None:
    """A role added to postgres-identities must join the denial probes above."""
    import re

    compose = (Path(__file__).resolve().parents[1] / "compose.yaml").read_text("utf-8")
    created = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) AS r", compose)
    assert created is not None
    roles = set(re.findall(r"'([a-z_]+)'", created.group(1)))
    assert roles - {"cap_oracle"} <= set(OPERATIONAL_PG)
    assert "cap_oracle" in roles and "cap_oracle" not in OPERATIONAL_PG


@pytest.mark.integration
def test_the_oracle_database_admits_only_the_evaluator_role() -> None:
    import psycopg

    with psycopg.connect(_admin_dsn("cap"), connect_timeout=10) as conn:
        owner = conn.execute(
            "SELECT pg_get_userbyid(datdba), has_database_privilege('public', oid, 'CONNECT')"
            " FROM pg_database WHERE datname = 'oracle'"
        ).fetchone()
        role = conn.execute(
            "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls"
            " FROM pg_roles WHERE rolname = 'cap_oracle'"
        ).fetchone()
        connectors = {
            row[0]
            for row in conn.execute(
                "SELECT r.rolname FROM pg_roles r, pg_database d"
                " WHERE d.datname = 'oracle' AND r.rolcanlogin AND NOT r.rolsuper"
                " AND has_database_privilege(r.oid, d.oid, 'CONNECT')"
            )
        }
    assert owner == ("cap_oracle", False)
    assert role == (False, False, False, False, False)
    assert connectors == {"cap_oracle"}


@pytest.mark.integration
@pytest.mark.parametrize("role", sorted(OPERATIONAL_PG))
def test_operational_database_roles_are_refused_by_the_oracle_store(role: str) -> None:
    import psycopg

    credentials = _env_file("credentials.env")
    with psycopg.connect(_admin_dsn("cap"), connect_timeout=10) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s AND rolcanlogin", (role,)
        ).fetchone()
    assert exists, f"{role} is not provisioned: the denial below would prove nothing"
    password = credentials[OPERATIONAL_PG[role]]
    psycopg.connect(_role_dsn(role, password, "postgres"), connect_timeout=10).close()
    with pytest.raises(psycopg.OperationalError) as refused:
        psycopg.connect(_role_dsn(role, password), connect_timeout=10)
    assert "permission denied for database" in str(refused.value)


@pytest.mark.integration
def test_the_evaluator_role_uses_its_store() -> None:
    import psycopg
    from psycopg import sql

    dsn = _env_file("evaluator.env")["CAP_ORACLE_PG_DSN"]
    table = sql.Identifier(f"probe_{uuid.uuid4().hex[:8]}")
    with psycopg.connect(dsn, connect_timeout=10, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE TABLE {} (truth text)").format(table))
        conn.execute(sql.SQL("INSERT INTO {} VALUES ('latent-defect')").format(table))
        row = conn.execute(sql.SQL("SELECT truth FROM {}").format(table)).fetchone()
        conn.execute(sql.SQL("DROP TABLE {}").format(table))
    assert row == ("latent-defect",)


def _s3(access_key: str, secret_key: str) -> Any:
    from cap_artifacts import S3Client, StoreConfig
    from cap_artifacts.sigv4 import Credentials

    endpoint = os.environ.get("CAP_S3_ENDPOINT")
    if not endpoint:
        pytest.fail(
            "CAP_S3_ENDPOINT is not set: run infra/compose/stack.sh up and export its env"
        )
    return S3Client(StoreConfig(endpoint, Credentials(access_key, secret_key)))


def _operational_s3() -> dict[str, tuple[str, str]]:
    mlflow = _env_file("mlflow.env")
    return {
        "writer": (os.environ["CAP_S3_ACCESS_KEY"], os.environ["CAP_S3_SECRET_KEY"]),
        "reader": (
            os.environ["CAP_S3_READER_ACCESS_KEY"],
            os.environ["CAP_S3_READER_SECRET_KEY"],
        ),
        "mlflow": (mlflow["AWS_ACCESS_KEY_ID"], mlflow["AWS_SECRET_ACCESS_KEY"]),
    }


@pytest.fixture(scope="module")
def oracle_object() -> str:
    """The evaluator creates its bucket and one Oracle object (positive control)."""
    evaluator = _env_file("evaluator.env")
    client = _s3(
        evaluator["CAP_ORACLE_S3_ACCESS_KEY"], evaluator["CAP_ORACLE_S3_SECRET_KEY"]
    )
    key = f"probe/{uuid.uuid4().hex}.json"
    try:
        client.create_bucket(ORACLE_BUCKET)
        put = client.request("PUT", ORACLE_BUCKET, key, body=b'{"truth": "x"}')
        assert put.status_code == 200, put.text
        assert client.request("GET", ORACLE_BUCKET, key).content == b'{"truth": "x"}'
        listed = client.request("GET", ORACLE_BUCKET, query={"list-type": "2"})
        assert listed.status_code == 200 and key.encode() in listed.content
    finally:
        client.close()
    return key


@pytest.mark.integration
@pytest.mark.parametrize("identity", ["writer", "reader", "mlflow"])
@pytest.mark.parametrize("operation", ["list", "get", "put"])
def test_operational_storage_identities_are_refused_by_the_oracle_bucket(
    identity: str, operation: str, oracle_object: str
) -> None:
    client = _s3(*_operational_s3()[identity])
    try:
        if operation == "list":
            response = client.request("GET", ORACLE_BUCKET, query={"list-type": "2"})
        elif operation == "get":
            response = client.request("GET", ORACLE_BUCKET, oracle_object)
        else:
            response = client.request(
                "PUT", ORACLE_BUCKET, f"{oracle_object}.x", body=b"x"
            )
    finally:
        client.close()
    assert response.status_code == 403, (identity, operation, response.status_code)
    assert b"AccessDenied" in response.content


@pytest.mark.integration
def test_the_evaluator_storage_identity_cannot_write_operational_buckets(
    oracle_object: str,
) -> None:
    evaluator = _env_file("evaluator.env")
    client = _s3(
        evaluator["CAP_ORACLE_S3_ACCESS_KEY"], evaluator["CAP_ORACLE_S3_SECRET_KEY"]
    )
    try:
        for bucket in ("cap-artifacts-rc-b", "cap-mlflow-artifacts"):
            response = client.request(
                "PUT", bucket, f"oracle-{oracle_object}", body=b"x"
            )
            assert response.status_code == 403, (bucket, response.status_code)
    finally:
        client.close()


def _nats_server() -> str:
    value = os.environ.get("CAP_NATS_URL")
    if not value:
        pytest.fail(
            "CAP_NATS_URL is not set: run infra/compose/stack.sh up and export its env"
        )
    url = urlparse(value)
    return f"{url.hostname}:{url.port}"


OPERATIONAL_NATS = {
    "cap-relay": "CAP_NATS_RELAY_PASSWORD",
    "cap-twin": "CAP_NATS_TWIN_PASSWORD",
    "cap-bff": "CAP_NATS_BFF_PASSWORD",
    "cap-monitor": "CAP_NATS_MONITOR_PASSWORD",
}


async def _nats(user: str, password: str, errors: list[str]) -> Any:
    import nats

    async def on_error(exc: Exception) -> None:
        errors.append(str(exc))

    return await nats.connect(
        f"nats://{_nats_server()}",
        user=user,
        password=password,
        connect_timeout=5,
        max_reconnect_attempts=0,
        allow_reconnect=False,
        error_cb=on_error,
    )


@pytest.mark.integration
@pytest.mark.parametrize("user", sorted(OPERATIONAL_NATS))
def test_operational_nats_users_cannot_read_or_write_the_oracle_channel(
    user: str,
) -> None:
    passwords = _env_file("nats.env")
    evaluator_password = passwords["CAP_NATS_EVALUATOR_PASSWORD"]

    async def attempt() -> tuple[list[bytes], list[str]]:
        errors: list[str] = []
        seen: list[bytes] = []
        operational = await _nats(user, passwords[OPERATIONAL_NATS[user]], errors)
        evaluator = await _nats("cap-evaluator", evaluator_password, [])
        try:

            async def record(message: Any) -> None:
                seen.append(message.data)

            await operational.subscribe(f"{ORACLE_SUBJECT}.>", cb=record)
            await operational.publish(f"{ORACLE_SUBJECT}.{user}", b"injected")
            await operational.flush(timeout=2)
            await evaluator.publish(f"{ORACLE_SUBJECT}.fact", b"truth")
            await evaluator.flush(timeout=2)
            await asyncio.sleep(0.5)
            return seen, errors
        finally:
            await evaluator.close()
            await operational.close()

    seen, errors = asyncio.run(attempt())
    assert seen == [], f"{user} received Oracle traffic"
    violations = [e for e in errors if "permissions violation" in e.lower()]
    assert any("subscription" in e.lower() for e in violations), errors
    assert any("publish" in e.lower() for e in violations), errors


@pytest.mark.integration
def test_the_evaluator_uses_the_oracle_channel_and_nothing_else() -> None:
    password = _env_file("nats.env")["CAP_NATS_EVALUATOR_PASSWORD"]

    async def attempt() -> tuple[list[bytes], list[str]]:
        errors: list[str] = []
        seen: list[bytes] = []
        nc = await _nats("cap-evaluator", password, errors)
        try:

            async def record(message: Any) -> None:
                seen.append(message.data)

            await nc.subscribe(f"{ORACLE_SUBJECT}.>", cb=record)
            await nc.publish(f"{ORACLE_SUBJECT}.fact", b"truth")
            await nc.publish(
                "cap.core.events", b"{}"
            )  # never into the operational plane
            await nc.flush(timeout=2)
            await asyncio.sleep(0.5)
            return seen, errors
        finally:
            await nc.close()

    seen, errors = asyncio.run(attempt())
    assert seen == [b"truth"]
    assert any(
        "permissions violation" in e.lower() and "cap.core.events" in e for e in errors
    ), errors
