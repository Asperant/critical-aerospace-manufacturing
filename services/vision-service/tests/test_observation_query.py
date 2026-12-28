from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cap_service_auth import ServiceAuthError, ServicePrincipal
from fastapi.testclient import TestClient
from vision_service.observation_query import (
    AI_VISION_READ_CLIENT,
    VISION_ISSUER,
    VISION_JWKS_URL,
    VISION_READ_CLIENT,
    VISION_READ_SCOPE,
    ObservationBinding,
    ObservationQueryError,
    ObservationReader,
    create_observation_query_app,
)

HERE = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
OBSERVATION = json.loads(
    (HERE / "contracts/v1/inspection-observation.no-defect-candidates.json").read_text()
)
OBSERVATION["context"]["branch_id"] = "branch-primary-7"
OBSERVATION["inference"] = {
    **OBSERVATION["inference"],
    "started_at": "2026-12-21T11:59:58Z",
    "completed_at": "2026-12-21T11:59:59Z",
}


class FakeConnection:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row
        self.statements: list[str] = []
        self.params: tuple[object, ...] | None = None

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def transaction(self) -> Any:
        return nullcontext()

    def execute(
        self, statement: str, params: tuple[object, ...] = ()
    ) -> FakeConnection:
        self.statements.append(statement)
        if "event_id = %s" in statement:
            self.params = params
            return self
        return self

    def fetchone(self) -> dict[str, object] | None:
        return self.row


class FakeVerifier:
    def __init__(
        self,
        *,
        allowed: bool = True,
        client_id: str = VISION_READ_CLIENT,
        audience: str = "vision-service",
        scopes: frozenset[str] = frozenset({VISION_READ_SCOPE}),
    ) -> None:
        self.allowed = allowed
        self.client_id = client_id
        self.audience = audience
        self.scopes = scopes

    def verify(self, token: str) -> ServicePrincipal:
        if token != "accepted" or not self.allowed:
            raise ServiceAuthError("CLIENT_NOT_ALLOWED")
        return ServicePrincipal(
            client_id=self.client_id,
            subject="service-reader",
            audience=self.audience,
            scopes=self.scopes,
            expires_at=NOW,
        )


def binding(**changes: object) -> ObservationBinding:
    values: dict[str, object] = {
        "observation_id": OBSERVATION["observation_id"],
        "world_id": OBSERVATION["context"]["world_id"],
        "simulation_run_id": OBSERVATION["context"]["simulation_run_id"],
        "branch_id": OBSERVATION["context"]["branch_id"],
        "serialized_component_id": OBSERVATION["subject"]["serialized_component_id"],
        "serialized_component_revision": OBSERVATION["subject"][
            "serialized_component_revision"
        ],
        "route_visit_id": OBSERVATION["subject"]["route_visit_id"],
        "maximum_age_seconds": 3600,
    }
    values.update(changes)
    return ObservationBinding(**values)  # type: ignore[arg-type]


def outbox_row(observation: dict[str, object] | None = None) -> dict[str, object]:
    value = OBSERVATION if observation is None else observation
    return {
        "event_id": value["observation_id"],
        "subject": "vision.inspection-observation.v1",
        "payload": {
            "envelope": {"event_id": value["observation_id"]},
            "payload": value,
        },
    }


def test_reads_one_exact_persisted_observation_in_read_only_transaction() -> None:
    connection = FakeConnection(outbox_row())
    result = ObservationReader(lambda: connection, clock=lambda: NOW).read(binding())
    assert result["contract"] == "vision.inspection-observation-query.v1"
    assert result["observation_id"] == OBSERVATION["observation_id"]
    assert result["observation_revision"] == "vision.inspection-observation.v1"
    assert connection.statements[0] == "SET TRANSACTION READ ONLY"
    assert connection.params == (OBSERVATION["observation_id"],)
    assert result["pipeline_identity"] == OBSERVATION["pipeline_identity"]
    assert result["observation"] == OBSERVATION
    assert "artifact_bytes" not in result


@pytest.mark.parametrize(
    "field,value",
    [
        ("world_id", "another-world"),
        ("simulation_run_id", "another-run"),
        ("branch_id", "another-branch"),
        ("serialized_component_id", "another-component"),
        ("serialized_component_revision", "stale-revision"),
        ("route_visit_id", "another-route-visit"),
        ("observation_id", "00000000-0000-0000-0000-000000000000"),
    ],
)
def test_rejects_any_mismatched_exact_binding(field: str, value: str) -> None:
    connection = FakeConnection(outbox_row())
    expected = (
        "OBSERVATION_ID_MISMATCH"
        if field == "observation_id"
        else "OBSERVATION_BINDING_MISMATCH"
    )
    with pytest.raises(ObservationQueryError, match=expected):
        ObservationReader(lambda: connection, clock=lambda: NOW).read(
            binding(**{field: value})
        )


def test_rejects_stale_or_incomplete_provenance() -> None:
    stale: dict[str, object] = {
        **OBSERVATION,
        "inference": {
            **OBSERVATION["inference"],
            "started_at": "2026-12-19T23:59:58Z",
            "completed_at": "2026-12-20T00:00:00Z",
        },
    }
    with pytest.raises(ObservationQueryError, match="OBSERVATION_STALE"):
        ObservationReader(
            lambda: FakeConnection(outbox_row(stale)), clock=lambda: NOW
        ).read(binding(maximum_age_seconds=60))
    incomplete: dict[str, object] = {**OBSERVATION, "pipeline_identity": {"models": []}}
    with pytest.raises(ObservationQueryError, match="PIPELINE_PROVENANCE_INCOMPLETE"):
        ObservationReader(
            lambda: FakeConnection(outbox_row(incomplete)), clock=lambda: NOW
        ).read(binding())


def test_http_boundary_requires_exact_reader_identity_and_scope() -> None:
    reader = ObservationReader(lambda: FakeConnection(outbox_row()), clock=lambda: NOW)
    app = create_observation_query_app(reader, FakeVerifier())  # type: ignore[arg-type]
    client = TestClient(app)
    path = (
        f"/internal/v1/worlds/{OBSERVATION['context']['world_id']}/runs/"
        f"{OBSERVATION['context']['simulation_run_id']}/branches/"
        f"{OBSERVATION['context']['branch_id']}/observations/{OBSERVATION['observation_id']}"
    )
    query = {
        "serialized_component_id": OBSERVATION["subject"]["serialized_component_id"],
        "serialized_component_revision": OBSERVATION["subject"][
            "serialized_component_revision"
        ],
        "route_visit_id": OBSERVATION["subject"]["route_visit_id"],
        "maximum_age_seconds": 3600,
    }
    assert client.get(path, params=query).status_code == 401
    response = client.get(
        path, params=query, headers={"Authorization": "Bearer accepted"}
    )
    assert response.status_code == 200
    assert response.json()["observation_id"] == OBSERVATION["observation_id"]


@pytest.mark.parametrize(
    "principal",
    [
        {"client_id": "cap-ai-intelligence"},
        {"audience": "manufacturing-core"},
        {"scopes": frozenset({VISION_READ_SCOPE, "vision:inspection:write"})},
        {"scopes": frozenset()},
    ],
)
def test_http_boundary_rejects_wrong_client_audience_or_scope(
    principal: dict[str, object],
) -> None:
    reader = ObservationReader(lambda: FakeConnection(outbox_row()), clock=lambda: NOW)
    app = create_observation_query_app(
        reader,
        FakeVerifier(**principal),  # type: ignore[arg-type]
    )
    response = TestClient(app).get(
        "/internal/v1/worlds/world-dev-001/runs/run-0007/branches/branch-primary-7/"
        f"observations/{OBSERVATION['observation_id']}",
        params={
            "serialized_component_id": OBSERVATION["subject"][
                "serialized_component_id"
            ],
            "serialized_component_revision": OBSERVATION["subject"][
                "serialized_component_revision"
            ],
            "route_visit_id": OBSERVATION["subject"]["route_visit_id"],
            "maximum_age_seconds": 3600,
        },
        headers={"Authorization": "Bearer accepted"},
    )
    assert response.status_code == 401


def test_observation_query_healthz_endpoint_responds_ok() -> None:
    app = create_observation_query_app(
        ObservationReader(lambda: FakeConnection(None)), FakeVerifier()
    )
    client = TestClient(app)
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["service"] == "vision-service"


def test_vision_migrate_reader_role_handles_dict_row_and_explicit_text_casts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vision_service import migrate as vision_migrate

    monkeypatch.setattr(
        vision_migrate, "migrate_consumer", lambda *args, **kwargs: False
    )
    monkeypatch.setattr(
        vision_migrate, "migrate_owned_schema", lambda *args, **kwargs: False
    )
    seen_sql: list[tuple[str, tuple[object, ...]]] = []

    class _FakeCursor:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    class _FakeInfo:
        user = "cap_migrator"

    class _FakeConn:
        info = _FakeInfo()

        def execute(
            self, sql_text: str, params: tuple[object, ...] = ()
        ) -> _FakeCursor:
            seen_sql.append((sql_text, params))
            if "FROM pg_catalog.pg_roles" in sql_text:
                return _FakeCursor(
                    {
                        "rolname": "cap_vision_reader",
                        "rolsuper": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolreplication": False,
                        "rolbypassrls": False,
                        "member": False,
                        "runtime_member": False,
                    }
                )
            if "GRANT USAGE ON SCHEMA" in sql_text:
                return _FakeCursor(
                    {"grant_sql": "GRANT USAGE ON SCHEMA vision TO cap_vision_reader"}
                )
            if "GRANT SELECT ON TABLE" in sql_text:
                return _FakeCursor(
                    {
                        "grant_sql": "GRANT SELECT ON TABLE vision.inspection_observation_outbox TO cap_vision_reader"
                    }
                )
            return _FakeCursor(None)

    vision_migrate.migrate(
        _FakeConn(), "cap_vision_runtime", reader_role="cap_vision_reader"
    )
    format_queries = [stmt for stmt, _ in seen_sql if "SELECT format(" in stmt]
    assert len(format_queries) == 2
    assert all("%s::text" in stmt and "AS grant_sql" in stmt for stmt in format_queries)
    assert any(
        stmt == "GRANT USAGE ON SCHEMA vision TO cap_vision_reader"
        for stmt, _ in seen_sql
    )
    assert any(
        stmt
        == "GRANT SELECT ON TABLE vision.inspection_observation_outbox TO cap_vision_reader"
        for stmt, _ in seen_sql
    )


def test_http_boundary_accepts_cap_ai_vision_reader() -> None:
    reader = ObservationReader(lambda: FakeConnection(outbox_row()), clock=lambda: NOW)
    app = create_observation_query_app(
        reader,
        FakeVerifier(client_id=AI_VISION_READ_CLIENT),  # type: ignore[arg-type]
    )
    response = TestClient(app).get(
        f"/internal/v1/worlds/{OBSERVATION['context']['world_id']}/runs/"
        f"{OBSERVATION['context']['simulation_run_id']}/branches/"
        f"{OBSERVATION['context']['branch_id']}/observations/{OBSERVATION['observation_id']}",
        params={
            "serialized_component_id": OBSERVATION["subject"][
                "serialized_component_id"
            ],
            "serialized_component_revision": OBSERVATION["subject"][
                "serialized_component_revision"
            ],
            "route_visit_id": OBSERVATION["subject"]["route_visit_id"],
            "maximum_age_seconds": 3600,
        },
        headers={"Authorization": "Bearer accepted"},
    )
    assert response.status_code == 200
    assert response.json()["observation_id"] == OBSERVATION["observation_id"]


def test_observation_reader_verifier_supports_allowed_clients_allowlist() -> None:
    from vision_service.observation_query import observation_reader_verifier

    verifier = observation_reader_verifier(
        {
            "CAP_VISION_READ_ISSUER": VISION_ISSUER,
            "CAP_VISION_READ_JWKS_URL": VISION_JWKS_URL,
            "CAP_VISION_READ_AUDIENCE": "vision-service",
            "CAP_VISION_READ_CLIENT_ID": VISION_READ_CLIENT,
            "CAP_VISION_READ_ALLOWED_CLIENTS": f"{VISION_READ_CLIENT},{AI_VISION_READ_CLIENT}",
        }
    )
    allowed = getattr(verifier, "_allowed", None)
    assert allowed == frozenset({VISION_READ_CLIENT, AI_VISION_READ_CLIENT})

    with pytest.raises(RuntimeError, match="identity configuration rejected"):
        observation_reader_verifier(
            {
                "CAP_VISION_READ_ISSUER": VISION_ISSUER,
                "CAP_VISION_READ_JWKS_URL": VISION_JWKS_URL,
                "CAP_VISION_READ_AUDIENCE": "vision-service",
                "CAP_VISION_READ_CLIENT_ID": VISION_READ_CLIENT,
                "CAP_VISION_READ_ALLOWED_CLIENTS": f"{VISION_READ_CLIENT},cap-unauthorized",
            }
        )
