"""Core snapshot bootstrap validation and exact scope handling."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from operational_twin.core_facility_snapshot_http import (
    CoreFacilitySnapshotHttpSource,
)
from operational_twin.facility_snapshot import (
    FacilitySnapshotError,
    FacilitySnapshotStore,
    _default_schema_path,
    reconcile_current_facility_snapshot,
)

FIXTURE = (
    Path(__file__).parents[2]
    / "manufacturing-core/contracts/v1/facility-state-snapshot.complete.json"
)


def _document() -> dict[str, Any]:
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    document["freshness"]["valid_until"] = (
        datetime.now(UTC) + timedelta(minutes=5)
    ).isoformat()
    return document


class _CredentialProvider:
    def __init__(self) -> None:
        self.binding: dict[str, str] | None = None

    def access_token(self, *, audience: str, scope: str) -> str:
        self.binding = {"audience": audience, "scope": scope}
        return "verified-service-token"


def test_core_http_source_uses_exact_service_binding_and_query_scope() -> None:
    document = _document()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=document)

    provider = _CredentialProvider()
    client = httpx.Client(
        base_url="https://core.internal",
        transport=httpx.MockTransport(handle),
    )
    source = CoreFacilitySnapshotHttpSource(
        client=client,
        credentials=provider,
        core_audience="core-api",
    )

    response = source.read_current(
        world_id="fixture-world",
        branch_id="PRIMARY",
        simulation_run_id="RUN-1",
        correlation_id="CORR-1",
        causation_id="CAUSE-1",
        trace_id="TRACE-1",
    )

    request = requests[0]
    assert response == document
    assert provider.binding == {
        "audience": "core-api",
        "scope": "core:facility-state:read",
    }
    assert request.url.path == ("/internal/v1/facility-state-snapshots/fixture-world")
    assert dict(request.url.params) == {
        "simulation_run_id": "RUN-1",
        "branch_id": "PRIMARY",
        "as_of_mode": "CURRENT",
    }
    assert request.headers["Authorization"] == "Bearer verified-service-token"
    assert request.headers["X-Correlation-Id"] == "CORR-1"
    assert request.headers["X-Causation-Id"] == "CAUSE-1"
    assert request.headers["X-Trace-Id"] == "TRACE-1"


def test_core_http_source_rejects_non_https_endpoint() -> None:
    with pytest.raises(FacilitySnapshotError, match="CORE_ENDPOINT_TRANSPORT_REJECTED"):
        CoreFacilitySnapshotHttpSource(
            client=httpx.Client(base_url="http://core.internal"),
            credentials=_CredentialProvider(),
            core_audience="core-api",
        )


def test_core_http_source_allows_only_explicit_demo_private_http() -> None:
    source = CoreFacilitySnapshotHttpSource(
        client=httpx.Client(base_url="http://demo-core:8081"),
        credentials=_CredentialProvider(),
        core_audience="manufacturing-core",
        allow_private_internal_http=True,
    )
    source._client.close()
    with pytest.raises(FacilitySnapshotError, match="CORE_ENDPOINT_TRANSPORT_REJECTED"):
        CoreFacilitySnapshotHttpSource(
            client=httpx.Client(base_url="http://public.example"),
            credentials=_CredentialProvider(),
            core_audience="manufacturing-core",
            allow_private_internal_http=True,
        )


def test_core_http_source_does_not_follow_redirects_or_accept_auth_failure() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://other.internal/"})

    client = httpx.Client(
        base_url="https://core.internal",
        transport=httpx.MockTransport(handle),
        follow_redirects=True,
    )
    source = CoreFacilitySnapshotHttpSource(
        client=client,
        credentials=_CredentialProvider(),
        core_audience="core-api",
    )

    with pytest.raises(FacilitySnapshotError, match="CORE_QUERY_NOT_ACCEPTED"):
        source.read_current(
            world_id="fixture-world",
            branch_id="PRIMARY",
            simulation_run_id="RUN-1",
            correlation_id="CORR-1",
            causation_id=None,
            trace_id="TRACE-1",
        )

    assert len(requests) == 1
    client.close()


def test_installed_image_schema_resolution_uses_copied_core_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_schema = Path(
        "/app/services/manufacturing-core/contracts/v1/facility-state-snapshot.v1.schema.json"
    )
    monkeypatch.setattr(Path, "is_file", lambda path: path == image_schema)

    assert _default_schema_path() == image_schema


class _Connection:
    def __init__(self) -> None:
        self.row: dict[str, Any] | None = None
        self.projection_status: str | None = "FRESH"
        self.fetchone_value: dict[str, Any] | None = None
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def transaction(self):
        return self

    def execute(self, query: str, params: tuple[Any, ...] = ()):
        self.queries.append((query, params))
        if "SELECT pg_advisory_xact_lock" in query:
            return self
        if "FROM twin.projection_revision" in query and "SELECT status" in query:
            self.fetchone_value = (
                {"status": self.projection_status}
                if self.projection_status is not None
                else None
            )
            return self
        if "FROM twin.projection_revision" in query:
            self.fetchone_value = None
            return self
        if "FROM twin.facility_snapshot" in query and "FOR UPDATE" in query:
            self.fetchone_value = self.row
            return self
        if "FROM twin.facility_snapshot" in query:
            self.fetchone_value = self.row
            return self
        if query.startswith("INSERT INTO twin.facility_snapshot"):
            self.row = {
                "document": json.loads(params[-1]),
                "projection_status": "FRESH",
                "freshness_status": params[-3],
                "completeness_status": params[-2],
                "simulation_run_id": params[2],
                "snapshot_revision": params[3],
                "snapshot_time": params[4],
            }
            self.fetchone_value = self.row
            return self
        if (
            query.startswith("UPDATE twin.facility_snapshot SET snapshot_time")
            and self.row
        ):
            self.row.update(
                snapshot_time=params[0],
                freshness_status=params[1],
                completeness_status=params[2],
                document=json.loads(params[3]),
                projection_status="FRESH",
            )
            return self
        if query.startswith("UPDATE twin.facility_snapshot") and self.row:
            self.row["projection_status"] = "STALE"
        return self

    def fetchone(self):
        return self.fetchone_value


class _SnapshotSource:
    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document
        self.request: dict[str, Any] | None = None

    def read_current(self, **request: Any) -> dict[str, Any]:
        self.request = request
        return self.document


def test_snapshot_validates_and_rejects_foreign_world_or_branch() -> None:
    store = FacilitySnapshotStore()
    document = _document()
    assert (
        store.validate(
            document, expected_world_id="fixture-world", expected_branch_id="PRIMARY"
        )
        == document
    )

    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_SCOPE_MISMATCH"):
        store.validate(
            document, expected_world_id="OTHER", expected_branch_id="PRIMARY"
        )
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_SCOPE_MISMATCH"):
        store.validate(
            document, expected_world_id="fixture-world", expected_branch_id="OTHER"
        )
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_SCOPE_MISMATCH"):
        store.validate(
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
            expected_simulation_run_id="OTHER-RUN",
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("equipment", 0, "equipment_state"), "ORACLE_FAILURE"),
        (("sources", 0, "correspondence_id"), None),
    ],
)
def test_snapshot_projection_rejects_invalid_complete_claims(
    path: tuple[str | int, ...], value: object
) -> None:
    document = copy.deepcopy(_document())
    target: Any = document
    for segment in path[:-1]:
        target = target[segment]
    target[path[-1]] = value

    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_CONTRACT_INVALID"):
        FacilitySnapshotStore().validate(
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )


def test_snapshot_bootstrap_is_idempotent_and_events_invalidate_the_cut() -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    document = _document()

    assert (
        store.replace(
            connection,
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "APPLIED"
    )
    assert (
        store.replace(
            connection,
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "UNCHANGED"
    )
    contradictory = copy.deepcopy(document)
    contradictory["equipment"][0]["equipment_state"] = "DOWN"
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_REVISION_CONFLICT"):
        store.replace(
            connection,
            contradictory,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
    assert (
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")
        == document
    )
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_SCOPE_MISMATCH"):
        store.read_current(
            connection,
            world_id="fixture-world",
            branch_id="PRIMARY",
            simulation_run_id="OTHER-RUN",
        )

    store.invalidate(connection, world_id="fixture-world", branch_id="PRIMARY")
    with pytest.raises(
        FacilitySnapshotError, match="SNAPSHOT_NOT_COMPLETE_AND_CURRENT"
    ):
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")


def test_reconciliation_refreshes_invalidated_cut_only_when_facts_match() -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    original = _document()
    assert (
        store.replace(
            connection,
            original,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "APPLIED"
    )

    store.invalidate(connection, world_id="fixture-world", branch_id="PRIMARY")
    refreshed = copy.deepcopy(original)
    refreshed_at = datetime.now(UTC) + timedelta(seconds=1)
    refreshed["snapshot_time"] = refreshed_at.isoformat()
    refreshed["as_of"] = refreshed_at.isoformat()
    refreshed["freshness"]["valid_until"] = (
        refreshed_at + timedelta(minutes=5)
    ).isoformat()
    for source in refreshed["sources"]:
        source["effective_at"] = refreshed_at.isoformat()

    assert (
        store.replace(
            connection,
            refreshed,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "APPLIED"
    )
    assert connection.row is not None
    assert connection.row["projection_status"] == "FRESH"
    assert connection.row["document"] == refreshed

    store.invalidate(connection, world_id="fixture-world", branch_id="PRIMARY")
    contradictory = copy.deepcopy(refreshed)
    contradictory["equipment"][0]["equipment_state"] = "DOWN"
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_REVISION_CONFLICT"):
        store.replace(
            connection,
            contradictory,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )


@pytest.mark.parametrize("status", ["STALE", "DEGRADED", None])
def test_snapshot_read_rejects_unavailable_or_stale_twin_projector(
    status: str | None,
) -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    store.replace(
        connection,
        _document(),
        expected_world_id="fixture-world",
        expected_branch_id="PRIMARY",
    )
    connection.projection_status = status

    with pytest.raises(
        FacilitySnapshotError, match="SNAPSHOT_TWIN_PROJECTION_NOT_FRESH"
    ):
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")


def test_reconciliation_binds_source_request_and_snapshot_to_exact_run() -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    source = _SnapshotSource(_document())

    result = reconcile_current_facility_snapshot(
        store=store,
        source=source,
        connect=lambda: connection,
        world_id="fixture-world",
        branch_id="PRIMARY",
        simulation_run_id="fixture-run",
        correlation_id="corr-reconcile",
        causation_id="event-reconcile",
        trace_id="trace-reconcile",
    )

    assert result == "APPLIED"
    assert source.request == {
        "world_id": "fixture-world",
        "branch_id": "PRIMARY",
        "simulation_run_id": "fixture-run",
        "correlation_id": "corr-reconcile",
        "causation_id": "event-reconcile",
        "trace_id": "trace-reconcile",
    }
    assert connection.row is not None
    assert connection.row["simulation_run_id"] == "fixture-run"


def test_partial_snapshot_is_stored_but_never_exported_as_complete() -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    document = _document()
    document["completeness"] = {
        "status": "PARTIAL",
        "missing_facts": ["equipment.M1.maintenance_state"],
    }
    document["equipment"][0]["maintenance_state"] = None
    document["freshness"] = {"status": "FRESH", "valid_until": None}

    assert (
        store.replace(
            connection,
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "APPLIED"
    )
    with pytest.raises(
        FacilitySnapshotError, match="SNAPSHOT_NOT_COMPLETE_AND_CURRENT"
    ):
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")
