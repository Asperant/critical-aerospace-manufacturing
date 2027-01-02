from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request as UrlRequest
from urllib.request import urlopen
from uuid import uuid4

import nats
import psycopg
from cap_observability.system_health import Target
from fastapi import Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from operational_twin import FacilitySnapshotError, FacilitySnapshotStore
from operations_bff.api import Session, correlation_id_of, reject_browser_authority
from operations_bff.composition import RuntimeSettings, build_app
from operations_bff.config import CookieSettings, LoginConfig, SessionConfig
from operations_bff.delegation import (
    HITL_AUDIENCE,
    actor_context_signer_from_environment,
    issue_session_actor_assertion,
)
from operations_bff.facility_state import (
    TWIN_SOURCE,
    EquipmentState,
    FacilityStateQuery,
    FacilityStateReader,
    FacilityStateService,
    FacilityStateSnapshot,
    LotState,
    RoutePosition,
    facility_state_from_core_snapshot,
)
from operations_bff.oidc import OidcSettings
from operations_bff.overview import (
    AttentionFact,
    OverviewQuery,
    OverviewService,
    SourceSnapshot,
    SourceUnavailable,
)
from psycopg.rows import DictRow, dict_row

from .config import Settings
from .demo_lab import mount_demo_lab
from .vision_bff_reader import DemoVisionInspectionReader


def _connection(settings: Settings) -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(
        settings.pg_dsn, row_factory=dict_row, connect_timeout=10
    )


def _core_showcase(settings: Settings, world_id: str, lot_id: str) -> dict[str, Any]:
    url = (
        f"{settings.core_url.rstrip('/')}/v1/showcase/{quote(lot_id, safe='')}"
        f"?world_id={quote(world_id, safe='')}"
    )
    with urlopen(url, timeout=5) as response:  # noqa: S310 - configured internal demo boundary
        if response.status != 200:
            raise RuntimeError(f"Core showcase query returned HTTP {response.status}")
        value = json.loads(response.read())
    if not isinstance(value, dict):
        raise RuntimeError("Core showcase query returned a non-object")
    return value


def _http_health(url: str) -> dict[str, Any]:
    """Probe a configured internal HTTP health/readiness resource."""
    try:
        with urlopen(url, timeout=3) as response:  # noqa: S310 - configured demo boundary
            return {
                "status": "UP" if 200 <= response.status < 300 else "DEGRADED",
                "detail": f"HTTP {response.status}",
            }
    except Exception as exc:  # noqa: BLE001 - health must report dependency failures
        return {"status": "DOWN", "detail": f"{type(exc).__name__}: {exc}"}


async def _jetstream_health(settings: Settings) -> dict[str, Any]:
    connection = None
    try:
        connection = await nats.connect(settings.nats_url, connect_timeout=3)
        jetstream = connection.jetstream()
        stream = await jetstream.stream_info(settings.stream)
        consumer = await jetstream.consumer_info(settings.stream, settings.durable)
        delivered = consumer.delivered
        return {
            "status": "UP",
            "detail": f"{settings.stream}/{settings.durable} connected",
            "stream": stream.config.name,
            "messages": stream.state.messages,
            "consumer": consumer.name,
            "consumer_sequence": None if delivered is None else delivered.consumer_seq,
            "stream_sequence": None if delivered is None else delivered.stream_seq,
            "num_ack_pending": consumer.num_ack_pending,
            "num_redelivered": consumer.num_redelivered,
        }
    except Exception as exc:  # noqa: BLE001 - health must report dependency failures
        return {"status": "DOWN", "detail": f"{type(exc).__name__}: {exc}"}
    finally:
        if connection is not None:
            await connection.drain()


def _jetstream_health_sync(settings: Settings) -> dict[str, Any]:
    try:
        return asyncio.run(_jetstream_health(settings))
    except Exception as exc:  # noqa: BLE001 - health must report event-loop failures
        return {"status": "DOWN", "detail": f"{type(exc).__name__}: {exc}"}


def _health_item(
    component_id: str, label: str, status: str, detail: str, **fields: Any
) -> dict[str, Any]:
    return {
        "id": component_id,
        "label": label,
        "status": status,
        "detail": detail,
        **fields,
    }


def _system_observability(
    settings: Settings,
    world_id: str,
    lot_id: str,
    core: dict[str, Any],
    applied: dict[str, Any] | None,
    revision: dict[str, Any] | None,
) -> dict[str, Any]:
    hold = core.get("hold_command")
    outbox = core.get("outbox")
    dispatch = core.get("dispatch_attempt")
    jetstream = _jetstream_health_sync(settings)

    try:
        with _connection(settings) as connection:
            connection.execute("SELECT 1").fetchone()
            twin_count_row = connection.execute(
                "SELECT count(*) AS count FROM twin.applied_event "
                "WHERE world_id=%s AND consumer_scope=%s",
                (world_id, settings.consumer_scope),
            ).fetchone()
            twin_update_count = (
                None if twin_count_row is None else twin_count_row.get("count")
            )
        postgres = _health_item(
            "postgresql", "PostgreSQL", "UP", "authenticated read completed"
        )
    except Exception as exc:  # noqa: BLE001 - expose a truthful degraded view
        postgres = _health_item(
            "postgresql", "PostgreSQL", "DOWN", f"{type(exc).__name__}: {exc}"
        )
        twin_update_count = None

    core_observability = core.get("observability", {})
    command_count = core_observability.get("commands")
    published_count = core_observability.get("published_events")
    active_hold_count = core_observability.get("active_holds")

    core_health = _http_health(f"{settings.core_url.rstrip('/')}/healthz")
    keycloak_health = _http_health(
        f"{os.environ.get('OPERATIONS_BFF_OIDC_ISSUER', '').rstrip('/')}/.well-known/openid-configuration"
    )
    revision_status = None if revision is None else revision.get("status")
    revision_event_id = None if revision is None else revision.get("source_event_id")
    twin_status = "UP" if revision is not None else "UNKNOWN"
    twin_detail = (
        f"projection {revision_status} at {revision_event_id}"
        if revision_status is not None and revision_event_id is not None
        else "no projection revision reported"
    )
    causation_id = None if hold is None else hold.get("causation_id")
    simulator_status = "OBSERVED" if causation_id else "UNKNOWN"
    simulator_detail = (
        f"causation {causation_id}"
        if causation_id
        else "no simulator causation reference reported"
    )
    architecture = [
        _health_item("simulator", "Simulator", simulator_status, simulator_detail),
        _health_item(
            "core",
            "Core",
            "REPORTED" if hold is not None else "NO_EVENT",
            "command outcome read through the internal Core boundary"
            if hold is not None
            else "no hold command outcome reported",
            command_id=None if hold is None else str(hold.get("command_id")),
        ),
        _health_item(
            "postgresql",
            "PostgreSQL",
            "READ" if postgres["status"] == "UP" else "UNAVAILABLE",
            postgres["detail"],
        ),
        _health_item(
            "outbox",
            "Transactional Outbox",
            "PUBLISHED"
            if outbox and outbox.get("publication_status") == "PUBLISHED"
            else ("PENDING" if outbox is not None else "NOT_REPORTED"),
            "Core event intent is published"
            if outbox and outbox.get("publication_status") == "PUBLISHED"
            else "Core has not reported a published event for this lot",
            outbox_id=None if outbox is None else outbox.get("outbox_id"),
            event_id=None if outbox is None else outbox.get("event_id"),
        ),
        _health_item(
            "nats",
            "NATS / JetStream",
            "CONNECTED" if jetstream["status"] == "UP" else "UNAVAILABLE",
            jetstream["detail"],
            consumer=jetstream.get("consumer"),
            messages=jetstream.get("messages"),
        ),
        _health_item(
            "twin",
            "Digital Twin",
            "UPDATED" if applied else twin_status,
            twin_detail,
            source_event_id=None if revision is None else revision_event_id,
        ),
        _health_item(
            "bff",
            "BFF",
            "SERVING",
            "authenticated showcase read model is serving this response",
        ),
    ]
    health = [
        postgres,
        _health_item("core", "Core", core_health["status"], core_health["detail"]),
        _health_item(
            "nats", "NATS / JetStream", jetstream["status"], jetstream["detail"]
        ),
        _health_item("digital-twin", "Digital Twin", twin_status, twin_detail),
        _health_item("bff", "BFF", "UP", "current authenticated response is serving"),
        _health_item(
            "keycloak", "Keycloak", keycloak_health["status"], keycloak_health["detail"]
        ),
    ]
    return {
        "architecture": architecture,
        "health": health,
        "counters": [
            {"id": "commands", "label": "Commands observed", "value": command_count},
            {
                "id": "published-events",
                "label": "Events published",
                "value": published_count,
            },
            {"id": "twin-updates", "label": "Twin updates", "value": twin_update_count},
            {"id": "active-holds", "label": "Active holds", "value": active_hold_count},
            {
                "id": "jetstream-messages",
                "label": "JetStream messages",
                "value": jetstream.get("messages"),
            },
        ],
        "selected_lot": lot_id,
        "world_id": world_id,
        "dispatch_status": None if dispatch is None else dispatch.get("status"),
    }


class TwinReader(FacilityStateReader):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._facility_snapshots = FacilitySnapshotStore()

    @property
    def name(self) -> str:
        return TWIN_SOURCE

    def _projection(
        self, world_id: str, branch_id: str
    ) -> tuple[str, str, datetime, tuple[dict[str, Any], ...]]:
        with _connection(self.settings) as connection:
            connection.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            row = connection.execute(
                "SELECT source_event_id, status, updated_at "
                "FROM twin.projection_revision "
                "WHERE world_id=%s AND branch_id=%s",
                (world_id, branch_id),
            ).fetchone()
            rows = tuple(
                connection.execute(
                    "SELECT aggregate_type, state, aggregate_id, aggregate_version "
                    "FROM twin.projection_entity WHERE world_id=%s AND branch_id=%s "
                    "ORDER BY aggregate_type, aggregate_id",
                    (world_id, branch_id),
                ).fetchall()
            )
        if (
            row is None
            or not isinstance(row.get("source_event_id"), str)
            or not row["source_event_id"].strip()
            or row.get("status") not in {"FRESH", "DEGRADED", "STALE"}
            or not isinstance(row.get("updated_at"), datetime)
            or row["updated_at"].tzinfo is None
        ):
            raise SourceUnavailable
        return row["source_event_id"], row["status"], row["updated_at"], rows

    def _scope(
        self,
        query: FacilityStateQuery | OverviewQuery,
        *,
        allow_run_scope: bool = False,
    ) -> tuple[str, str]:
        if (
            not isinstance(query.world_id, str)
            or not query.world_id.strip()
            or query.actor.world_id != query.world_id
            or (query.simulation_run_id is not None and not allow_run_scope)
            or query.as_of is not None
        ):
            # The persisted Twin projection has world/branch scope only. It has
            # no historical snapshot query.
            raise SourceUnavailable
        branch_id = (
            self.settings.branch_id if query.branch_id is None else query.branch_id
        )
        if not isinstance(branch_id, str) or not branch_id.strip():
            raise SourceUnavailable
        return query.world_id, branch_id

    def _current_facility_snapshot(
        self, world_id: str, branch_id: str
    ) -> dict[str, Any] | None:
        try:
            with _connection(self.settings) as connection, connection.transaction():
                connection.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
                return self._facility_snapshots.read_current(
                    connection, world_id=world_id, branch_id=branch_id
                )
        except FacilitySnapshotError as exc:
            if exc.code == "SNAPSHOT_TWIN_PROJECTION_NOT_FRESH":
                return self._last_complete_facility_snapshot(world_id, branch_id)
            if exc.code == "SNAPSHOT_NOT_FOUND":
                return None
            raise SourceUnavailable from exc

    def _last_complete_facility_snapshot(
        self, world_id: str, branch_id: str
    ) -> dict[str, Any] | None:
        """Read a validated last-known cut while Twin explicitly reports stale.

        Twin's revision status is the freshness authority. The persisted Core
        snapshot remains usable only as a complete, unexpired, scope-bound
        last-known view, and the status is copied onto the response so callers
        cannot mistake it for current state.
        """
        try:
            with _connection(self.settings) as connection, connection.transaction():
                connection.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
                revision = connection.execute(
                    "SELECT status FROM twin.projection_revision "
                    "WHERE world_id=%s AND branch_id=%s",
                    (world_id, branch_id),
                ).fetchone()
                status = revision.get("status") if revision is not None else None
                if status not in {"STALE", "DEGRADED"}:
                    raise SourceUnavailable
                row = connection.execute(
                    "SELECT document, projection_status, freshness_status, "
                    "completeness_status, snapshot_revision, simulation_run_id "
                    "FROM twin.facility_snapshot WHERE world_id=%s AND branch_id=%s",
                    (world_id, branch_id),
                ).fetchone()
                if (
                    row is None
                    or row.get("projection_status") != "STALE"
                    or row.get("freshness_status") != "FRESH"
                    or row.get("completeness_status") != "COMPLETE"
                ):
                    raise SourceUnavailable
                value = row.get("document")
                if isinstance(value, str):
                    value = json.loads(value)
                snapshot = self._facility_snapshots.validate(
                    value,
                    expected_world_id=world_id,
                    expected_branch_id=branch_id,
                    expected_simulation_run_id=row.get("simulation_run_id"),
                )
                if (
                    snapshot["snapshot_revision"] != row.get("snapshot_revision")
                    or snapshot["completeness"]["status"] != "COMPLETE"
                    or snapshot["freshness"]["status"] != "FRESH"
                    or snapshot["freshness"]["valid_until"] is None
                ):
                    raise SourceUnavailable
                snapshot["freshness"] = {**snapshot["freshness"], "status": status}
                return snapshot
        except (FacilitySnapshotError, ValueError, TypeError, KeyError) as exc:
            raise SourceUnavailable from exc

    @staticmethod
    def _snapshot_to_facility_state(
        snapshot: dict[str, Any],
    ) -> FacilityStateSnapshot:
        return facility_state_from_core_snapshot(
            snapshot, allow_validated_stale=snapshot["freshness"]["status"] != "FRESH"
        )

    def read(self, query: FacilityStateQuery) -> FacilityStateSnapshot:
        world_id, branch_id = self._scope(query, allow_run_scope=True)
        snapshot = self._current_facility_snapshot(world_id, branch_id)
        if snapshot is not None:
            if (
                query.simulation_run_id is not None
                and query.simulation_run_id != snapshot["simulation_context"]["run_id"]
            ):
                raise SourceUnavailable
            return self._snapshot_to_facility_state(snapshot)
        if query.simulation_run_id is not None:
            raise SourceUnavailable
        revision, freshness, as_of, rows = self._projection(world_id, branch_id)
        lots: list[LotState] = []
        equipment: list[EquipmentState] = []
        for row in rows:
            state = row["state"]
            if not isinstance(state, dict):
                raise SourceUnavailable
            if row["aggregate_type"] == "Lot":
                route = state.get("route_position")
                required = (
                    "lifecycle_state",
                    "execution_state",
                    "hold_state",
                    "epistemic_class",
                )
                if any(key not in state or state[key] is None for key in required):
                    # Some current events project only partial lot facts; do not
                    # fill the facility contract with demo defaults.
                    raise SourceUnavailable
                if not isinstance(route, dict) or any(
                    key not in route
                    for key in (
                        "route_id",
                        "visit_id",
                        "position",
                        "operation_class_id",
                    )
                ):
                    raise SourceUnavailable
                lots.append(
                    LotState(
                        lot_id=row["aggregate_id"],
                        revision=str(row["aggregate_version"]),
                        lifecycle_state=state["lifecycle_state"],
                        execution_state=state["execution_state"],
                        hold_state=state["hold_state"],
                        route_position=RoutePosition(
                            route_id=route["route_id"],
                            visit_id=route["visit_id"],
                            position=route["position"],
                            operation_class_id=route["operation_class_id"],
                        ),
                        epistemic_class=state["epistemic_class"],
                        freshness=freshness,
                    )
                )
            elif row["aggregate_type"] == "Equipment":
                required = (
                    "equipment_state",
                    "maintenance_state",
                    "epistemic_class",
                )
                if any(key not in state or state[key] is None for key in required):
                    raise SourceUnavailable
                equipment.append(
                    EquipmentState(
                        equipment_id=row["aggregate_id"],
                        revision=str(row["aggregate_version"]),
                        equipment_state=state["equipment_state"],
                        maintenance_state=state["maintenance_state"],
                        epistemic_class=state["epistemic_class"],
                        freshness=freshness,
                    )
                )
        return FacilityStateSnapshot(
            source=TWIN_SOURCE,
            revision=revision,
            as_of=as_of,
            freshness=freshness,
            equipment=tuple(equipment),
            lots=tuple(lots),
        )

    def read_overview(self, query: OverviewQuery) -> SourceSnapshot:
        world_id, branch_id = self._scope(query)
        revision, freshness, as_of, rows = self._projection(world_id, branch_id)
        facts: list[AttentionFact] = []
        for row in rows:
            state = row["state"]
            if not isinstance(state, dict):
                raise SourceUnavailable
            if row["aggregate_type"] == "Lot" and state.get("hold_id"):
                facts.append(
                    AttentionFact(
                        item_id=f"hold/{row['aggregate_id']}",
                        kind="QUALITY_EXCURSION",
                        epistemic_class=str(state.get("epistemic_class", "OBSERVED")),
                        subject_type="Lot",
                        subject_id=row["aggregate_id"],
                        summary=str(state.get("hold_reason", "Material hold active")),
                    )
                )
        return SourceSnapshot(
            source=TWIN_SOURCE,
            revision=revision,
            as_of=as_of,
            freshness=freshness,
            items=tuple(facts),
        )


class OverviewReader:
    name = TWIN_SOURCE

    def __init__(self, reader: TwinReader) -> None:
        self.reader = reader

    def read(self, query: OverviewQuery) -> SourceSnapshot:
        return self.reader.read_overview(query)


def demo_health_targets(settings: Settings) -> list[Target]:
    """WP-UI-009: what the demo BFF can observe from inside the Compose network.

    Workers and services without a ``cap.health/v1`` HTTP health surface stay
    ``NO_DATA`` here, while the host-side SystemHealth aggregator (WP-OBS-003)
    observes them directly.
    """
    core = settings.core_url.rstrip("/")
    return [
        Target("manufacturing-core", "REQUIRED", "http", url=f"{core}/healthz"),
        Target(
            "manufacturing-core-outbox-relay",
            "REQUIRED",
            "docker",
            container="demo-relay",
        ),
        Target("digital-twin-service", "REQUIRED", "docker", container="demo-twin"),
        Target(
            "command-center-web", "REQUIRED", "http", url="http://demo-ui:8080/healthz"
        ),
        Target("manufacturing-simulator", "DEGRADABLE", "none"),
        Target("vision-service", "DEGRADABLE", "none"),
        Target("ai-intelligence-service", "DEGRADABLE", "none"),
        Target("scheduler-service", "DEGRADABLE", "none"),
        Target("automation-service", "DEGRADABLE", "none"),
    ]


def create_app():
    if not os.environ.get(
        "OPERATIONS_BFF_ACTOR_CONTEXT_PRIVATE_KEY_FILE"
    ) and os.path.isfile("/run/cap/actor-context-private.pem"):
        os.environ["OPERATIONS_BFF_ACTOR_CONTEXT_PRIVATE_KEY_FILE"] = (
            "/run/cap/actor-context-private.pem"
        )
    settings = Settings.from_env()
    environment = "demo"
    oidc = OidcSettings(
        issuer=os.environ["OPERATIONS_BFF_OIDC_ISSUER"],
        client_id=os.environ["OPERATIONS_BFF_OIDC_CLIENT_ID"],
        redirect_uri=os.environ["OPERATIONS_BFF_OIDC_REDIRECT_URI"],
        environment_id=environment,
        client_secret=os.environ.get("OPERATIONS_BFF_OIDC_CLIENT_SECRET") or None,
        allow_insecure_http=os.environ.get("OPERATIONS_BFF_OIDC_ALLOW_INSECURE_HTTP")
        == "1",
        browser_issuer=os.environ.get("OPERATIONS_BFF_OIDC_BROWSER_ISSUER") or None,
        redirect_uris=tuple(
            os.environ.get("OPERATIONS_BFF_OIDC_REDIRECT_URIS", "").split()
        ),
        browser_issuers=tuple(
            os.environ.get("OPERATIONS_BFF_OIDC_BROWSER_ISSUERS", "").split()
        ),
    )
    ai_url = os.environ.get("OPERATIONS_BFF_AI_URL", "").strip() or None
    ai_world_id = os.environ.get("OPERATIONS_BFF_AI_WORLD_ID", "").strip() or (
        settings.world_id if ai_url else None
    )
    automation_history_url = (
        os.environ.get("OPERATIONS_BFF_AUTOMATION_HISTORY_URL", "").strip() or None
    )
    hitl_url = os.environ.get("OPERATIONS_BFF_HITL_URL", "").strip() or None
    hitl_world_id = os.environ.get("OPERATIONS_BFF_HITL_WORLD_ID", "").strip() or (
        settings.world_id if hitl_url else None
    )
    hitl_run_id = os.environ.get("OPERATIONS_BFF_HITL_RUN_ID", "").strip() or None
    hitl_branch_id = os.environ.get("OPERATIONS_BFF_HITL_BRANCH_ID", "").strip() or (
        "PRIMARY" if hitl_url else None
    )
    runtime = RuntimeSettings(
        oidc=oidc,
        cookie=CookieSettings(same_site="lax"),
        session=SessionConfig(),
        login=LoginConfig(),
        post_login_path="/",
        core_url=settings.core_url,
        core_world_id=settings.world_id,
        ai_url=ai_url,
        ai_world_id=ai_world_id,
        hitl_url=hitl_url,
        hitl_world_id=hitl_world_id,
        hitl_run_id=hitl_run_id,
        hitl_branch_id=hitl_branch_id,
        automation_history_url=automation_history_url,
    )
    reader = TwinReader(settings)
    inspections = DemoVisionInspectionReader.from_env(settings.pg_dsn)
    app = build_app(
        runtime,
        overview=OverviewService(OverviewReader(reader)),
        facility_state=FacilityStateService(reader),
        health_targets=demo_health_targets(settings),
        inspections=inspections,
    )
    mount_demo_lab(app, settings)

    @app.get("/v1/showcase", operation_id="getShowcase")
    def get_showcase(
        request: Request,
        auth: Session,
        world_id: str = Query(min_length=1, pattern=r"\S"),
        lot_id: str = Query("DEMO-LOT-001", min_length=1, pattern=r"\S"),
    ) -> JSONResponse:
        del auth
        if world_id != settings.world_id:
            return JSONResponse(
                {
                    "error_code": "WORLD_SCOPE_REJECTED",
                    "message": "world scope rejected",
                },
                status_code=409,
            )
        core = _core_showcase(settings, world_id, lot_id)
        with _connection(settings) as connection:
            applied = connection.execute(
                "SELECT event_id, applied_at FROM twin.applied_event "
                "WHERE consumer_scope=%s AND aggregate_id=%s AND world_id=%s "
                "ORDER BY applied_at DESC LIMIT 1",
                (settings.consumer_scope, lot_id, world_id),
            ).fetchone()
            revision = connection.execute(
                "SELECT source_event_id, status, updated_at FROM twin.projection_revision "
                "WHERE world_id=%s AND branch_id=%s",
                (world_id, settings.branch_id),
            ).fetchone()

        hold = core.get("hold_command")
        dispatch = core.get("dispatch_attempt")
        outbox = core.get("outbox")
        timeline: list[dict[str, Any]] = []
        if hold is not None and hold.get("causation_id"):
            timeline.append(
                {
                    "id": f"simulator-{hold['causation_id']}",
                    "kind": "SIMULATOR_TRIGGER",
                    "label": "Simulator quality event observed",
                    "status": "OBSERVED",
                    "source": "manufacturing-simulator → Core command boundary",
                    "occurred_at": hold.get("created_at"),
                    "event_ref": hold["causation_id"],
                }
            )
        if hold is not None and hold.get("status") == "ACCEPTED":
            timeline.append(
                {
                    "id": f"command-{hold['command_id']}",
                    "kind": "COMMAND_ACCEPTED",
                    "label": "Core hold command accepted",
                    "status": "ACCEPTED",
                    "source": "manufacturing-core",
                    "occurred_at": hold.get("created_at"),
                    "command_id": str(hold["command_id"]),
                    "event_ref": hold.get("causation_id"),
                }
            )
        if outbox is not None and outbox.get("publication_status") == "PUBLISHED":
            timeline.append(
                {
                    "id": f"outbox-{outbox['outbox_id']}",
                    "kind": "EVENT_PUBLISHED",
                    "label": "Hold event published",
                    "status": "PUBLISHED",
                    "source": "core.outbox → NATS/JetStream",
                    "occurred_at": outbox.get("created_at"),
                    "event_id": outbox.get("event_id"),
                    "outbox_id": outbox.get("outbox_id"),
                }
            )
        if applied is not None:
            timeline.append(
                {
                    "id": f"twin-{applied['event_id']}",
                    "kind": "TWIN_UPDATED",
                    "label": "Digital Twin projection updated",
                    "status": "FRESH"
                    if revision and revision["status"] == "FRESH"
                    else "STALE",
                    "source": "digital-twin-service",
                    "occurred_at": applied.get("applied_at"),
                    "event_id": applied.get("event_id"),
                }
            )
        if dispatch is not None:
            timeline.append(
                {
                    "id": f"dispatch-{dispatch['command_id']}",
                    "kind": "DISPATCH_BLOCKED",
                    "label": "Dispatch blocked — active quality hold",
                    "status": dispatch.get("error_code") or dispatch.get("status"),
                    "source": "manufacturing-core",
                    "occurred_at": dispatch.get("created_at"),
                    "command_id": str(dispatch["command_id"]),
                    "error_code": dispatch.get("error_code"),
                }
            )
        observability = _system_observability(
            settings, world_id, lot_id, core, applied, revision
        )
        return JSONResponse(
            jsonable_encoder(
                {
                    "contract_version": "bff.showcase.v1",
                    "meta": {
                        "world_id": world_id,
                        "lot_id": lot_id,
                        "freshness": revision["status"] if revision else "STALE",
                        "correlation_id": correlation_id_of(request),
                    },
                    "timeline": timeline,
                    "dispatch": dispatch,
                    "identities": {
                        "command_id": None if hold is None else str(hold["command_id"]),
                        "simulator_event_ref": None
                        if hold is None
                        else hold.get("causation_id"),
                        "event_id": None if outbox is None else outbox.get("event_id"),
                        "outbox_id": None
                        if outbox is None
                        else outbox.get("outbox_id"),
                        "twin_source_event_id": None
                        if revision is None
                        else revision.get("source_event_id"),
                        "twin_status": None
                        if revision is None
                        else revision.get("status"),
                    },
                    **observability,
                }
            ),
            headers={"Cache-Control": "no-store"},
        )

    def _service_token(
        scope: str, *, use_activation_client: bool = False
    ) -> str | None:
        token_url = os.environ.get("CAP_KEYCLOAK_TOKEN_URL", "").strip()
        if use_activation_client:
            client_id = os.environ.get(
                "CAP_SCHEDULE_ACTIVATION_CLIENT_ID",
                "cap-automation-schedule-activation",
            ).strip()
            client_secret = os.environ.get(
                "CAP_SCHEDULE_ACTIVATION_CLIENT_SECRET", ""
            ).strip()
        else:
            client_id = os.environ.get(
                "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID",
                "cap-core-schedule-activation-facts-reader",
            ).strip()
            client_secret = os.environ.get(
                "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET", ""
            ).strip()
        if not (token_url and client_id and client_secret):
            return None
        body = urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": scope,
            }
        ).encode("utf-8")
        req = UrlRequest(
            token_url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:  # noqa: S310 - configured internal IdP
            parsed = json.loads(resp.read().decode("utf-8"))
        return str(parsed["access_token"])

    def _http_json(
        url: str,
        *,
        method: str = "GET",
        token: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = UrlRequest(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=10) as resp:  # noqa: S310 - configured internal service
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                parsed = json.loads(raw) if raw else {}
            except ValueError:
                parsed = {"detail": raw or exc.reason}
            return exc.code, parsed
        except URLError as exc:
            return 503, {
                "error_code": "SERVICE_UNAVAILABLE",
                "message": str(exc.reason),
            }

    @app.get("/v1/planning/overview", operation_id="getPlanningOverview")
    def get_planning_overview(
        request: Request,
        auth: Session,
        world_id: str = Query(default="DEMO-WORLD", min_length=1, pattern=r"\S"),
    ) -> JSONResponse:
        del auth, request
        if world_id != settings.world_id:
            return JSONResponse(
                {
                    "error_code": "WORLD_SCOPE_REJECTED",
                    "message": "world scope rejected",
                },
                status_code=409,
            )
        run_id = hitl_run_id or "run-c35-primary"
        branch_id = hitl_branch_id or "main"
        scheduler_url = os.environ.get("CAP_SCHEDULER_URL", "").strip().rstrip("/")
        validator_url = os.environ.get("CAP_VALIDATOR_URL", "").strip().rstrip("/")

        plan_wire: dict[str, Any] | None = None
        evidence_payload: dict[str, Any] | None = None
        errors: list[str] = []

        if scheduler_url:
            try:
                sch_token = _service_token("scheduler:dispatch-facts:read")
                if sch_token:
                    st, body = _http_json(
                        f"{scheduler_url}/internal/v1/recovery-plans"
                        f"?world_id={quote(world_id)}&run_id={quote(run_id)}"
                        f"&branch_id={quote(branch_id)}&limit=1",
                        token=sch_token,
                    )
                    if st == 200 and body.get("items"):
                        plan_wire = body["items"][0].get("recovery_plan")
                    elif st >= 400:
                        errors.append(f"scheduler HTTP {st}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"scheduler unavailable: {exc}")

        if validator_url:
            try:
                val_token = _service_token("validator:schedule-evidence:read")
                if val_token:
                    st, body = _http_json(
                        f"{validator_url}/internal/v1/schedule-validation-evidence"
                        f"?world_id={quote(world_id)}&run_id={quote(run_id)}"
                        f"&branch_id={quote(branch_id)}&limit=1",
                        token=val_token,
                    )
                    if st == 200 and body.get("items"):
                        evidence_payload = body["items"][0]
                    elif st >= 400:
                        errors.append(f"validator HTTP {st}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"validator unavailable: {exc}")

        return JSONResponse(
            jsonable_encoder(
                {
                    "world_id": world_id,
                    "run_id": run_id,
                    "branch_id": branch_id,
                    "plan": plan_wire,
                    "evidence": evidence_payload,
                    "errors": errors,
                }
            ),
            headers={"Cache-Control": "no-store"},
        )

    @app.post(
        "/v1/planning/schedules/activate", operation_id="activatePlanningSchedule"
    )
    async def activate_planning_schedule(
        request: Request,
        auth: Session,
    ) -> JSONResponse:
        if "MANUFACTURING_OPERATIONS" not in auth.actor.roles:
            return JSONResponse(
                {
                    "error_code": "APPROVAL_ROLE_REQUIRED",
                    "message": "MANUFACTURING_OPERATIONS role is required to activate schedules.",
                },
                status_code=403,
            )
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                {"error_code": "INVALID_JSON", "message": "Request body must be JSON."},
                status_code=400,
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                {
                    "error_code": "INVALID_JSON",
                    "message": "Request body must be an object.",
                },
                status_code=400,
            )
        reject_browser_authority(payload)
        if str(payload.get("world_id", "")) != settings.world_id:
            return JSONResponse(
                {
                    "error_code": "WORLD_SCOPE_REJECTED",
                    "message": "world scope rejected",
                },
                status_code=409,
            )
        act_token = _service_token("core:schedule:activate", use_activation_client=True)
        if not act_token:
            return JSONResponse(
                {
                    "error_code": "ACTIVATION_CLIENT_UNAVAILABLE",
                    "message": "Schedule activation service credentials are not configured.",
                },
                status_code=503,
            )
        try:
            core_body = {
                "contract_version": "core.schedule-activation.v1",
                "command_id": str(payload.get("command_id") or uuid4()),
                "idempotency_key": str(
                    payload.get("idempotency_key") or f"bff-act-{uuid4().hex[:12]}"
                ),
                "world_id": str(payload["world_id"]),
                "proposal_id": str(payload["proposal_id"]),
                "schedule_id": str(payload["schedule_id"]),
                "schedule_revision": str(payload["schedule_revision"]),
                "run_id": str(payload["run_id"]),
                "branch_id": str(payload["branch_id"]),
                "validator_evidence_id": str(payload["validator_evidence_id"]),
                "validator_evidence_digest": str(payload["validator_evidence_digest"]),
                "approval_id": str(payload["approval_id"]),
                "policy_revision": str(payload["policy_revision"]),
                "expires_at": str(payload["expires_at"]),
            }
        except KeyError as exc:
            return JSONResponse(
                {
                    "error_code": "INVALID_REQUEST",
                    "message": f"Missing required field: {exc.args[0]}",
                },
                status_code=422,
            )
        status, body = _http_json(
            f"{settings.core_url.rstrip('/')}/v1/schedules/activate",
            method="POST",
            token=act_token,
            payload=core_body,
        )
        return JSONResponse(jsonable_encoder(body), status_code=status)

    @app.post("/v1/planning/approval-requests", operation_id="requestPlanningApproval")
    async def request_planning_approval(
        request: Request,
        auth: Session,
    ) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                {"error_code": "INVALID_JSON", "message": "Request body must be JSON."},
                status_code=400,
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                {
                    "error_code": "INVALID_JSON",
                    "message": "Request body must be an object.",
                },
                status_code=400,
            )
        reject_browser_authority(payload)
        forbidden_binding_keys = {
            "binding",
            "authority",
            "proposal_id",
            "proposal_revision",
            "schedule_id",
            "schedule_revision",
            "recovery_plan_id",
            "recovery_plan_content_digest",
            "source_digest",
            "source_revision_id",
            "status",
            "approver_role",
        } & set(payload)
        if forbidden_binding_keys:
            return JSONResponse(
                {
                    "error_code": "AUTHORITY_FIELDS_FORBIDDEN",
                    "message": (
                        "Browser must not supply approval binding or authority fields: "
                        + ", ".join(sorted(forbidden_binding_keys))
                    ),
                },
                status_code=400,
            )
        world_id = str(payload.get("world_id", "")).strip()
        if world_id != settings.world_id:
            return JSONResponse(
                {
                    "error_code": "WORLD_SCOPE_REJECTED",
                    "message": "world scope rejected",
                },
                status_code=409,
            )
        if not hitl_url:
            return JSONResponse(
                {
                    "error_code": "HITL_UNAVAILABLE",
                    "message": "HITL approval service is not configured.",
                },
                status_code=503,
            )
        run_id = hitl_run_id or "run-c35-primary"
        branch_id = hitl_branch_id or "main"
        scheduler_url = os.environ.get("CAP_SCHEDULER_URL", "").strip().rstrip("/")
        validator_url = os.environ.get("CAP_VALIDATOR_URL", "").strip().rstrip("/")
        if not (scheduler_url and validator_url):
            return JSONResponse(
                {
                    "error_code": "PLANNING_SOURCES_UNAVAILABLE",
                    "message": "Scheduler and Validator services must be configured.",
                },
                status_code=503,
            )

        sch_token = _service_token("scheduler:dispatch-facts:read")
        val_token = _service_token("validator:schedule-evidence:read")
        bff_token_url = os.environ.get("CAP_KEYCLOAK_TOKEN_URL", "").strip()
        bff_client_secret = os.environ.get(
            "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET", ""
        ).strip()
        if not (sch_token and val_token and bff_token_url and bff_client_secret):
            return JSONResponse(
                {
                    "error_code": "SERVICE_CREDENTIALS_UNAVAILABLE",
                    "message": "Required service credentials are unavailable.",
                },
                status_code=503,
            )

        st_plan, plan_body = _http_json(
            f"{scheduler_url}/internal/v1/recovery-plans"
            f"?world_id={quote(world_id)}&run_id={quote(run_id)}"
            f"&branch_id={quote(branch_id)}&limit=1",
            token=sch_token,
        )
        st_ev, ev_body = _http_json(
            f"{validator_url}/internal/v1/schedule-validation-evidence"
            f"?world_id={quote(world_id)}&run_id={quote(run_id)}"
            f"&branch_id={quote(branch_id)}&limit=1",
            token=val_token,
        )
        if st_plan != 200 or not plan_body.get("items"):
            return JSONResponse(
                {
                    "error_code": "RECOVERY_PLAN_UNAVAILABLE",
                    "message": "No RecoveryPlan found for this world/run/branch.",
                },
                status_code=409,
            )
        if st_ev != 200 or not ev_body.get("items"):
            return JSONResponse(
                {
                    "error_code": "VALIDATION_EVIDENCE_UNAVAILABLE",
                    "message": "No ValidationEvidence found for this world/run/branch.",
                },
                status_code=409,
            )

        plan_wire = plan_body["items"][0].get("recovery_plan") or {}
        evidence = ev_body["items"][0]
        src_binding = evidence.get("source_binding") or {}
        plan_id = str(plan_wire.get("recovery_plan_id", ""))
        plan_digest = str(plan_wire.get("content_digest", ""))
        if (
            evidence.get("status") != "VALID"
            or not plan_id
            or src_binding.get("plan_id") != plan_id
            or src_binding.get("plan_content_digest") != plan_digest
        ):
            return JSONResponse(
                {
                    "error_code": "VALIDATION_BINDING_INVALID",
                    "message": "RecoveryPlan does not have matching VALID evidence.",
                },
                status_code=409,
            )

        from cap_authority_policy import (
            AuthorityPolicy,
            EvaluationContext,
            WorldType,
        )

        policy = AuthorityPolicy.load_default()
        policy_res = policy.evaluate(
            EvaluationContext(
                action_id="ActivateSchedule",
                action_version=1,
                policy_version="1.2.0",
                world_id=world_id,
                world_type=WorldType.PRIMARY,
                variant=None,
                scope_bounded=True,
                validation_deterministic=True,
                state_fresh=True,
                preconditions_explicit=True,
                impact_acceptable=True,
                policy_preapproved=True,
                auditable=True,
                trigger_fact_verified=True,
            )
        )

        now = datetime.now(UTC)
        raw_ts = evidence.get("validated_at") or evidence.get("created_at")
        base_dt = (
            datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00")).astimezone(UTC)
            if raw_ts
            else now.replace(hour=0, minute=0, second=0, microsecond=0)
        )
        exp_dt = base_dt + timedelta(hours=24)
        if exp_dt <= now + timedelta(minutes=5):
            exp_dt = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
                days=2
            )
        expires_at = exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        proposal_id = str(evidence["proposal_id"])
        schedule_id = str(evidence["schedule_id"])
        schedule_revision = str(evidence["schedule_revision"])
        source_digest = str(evidence["source_digest"])
        evidence_id = str(evidence["evidence_id"])
        evidence_digest = str(evidence["evidence_digest"])
        cand_id = str(
            src_binding.get("candidate_id")
            or plan_wire.get("recommended_candidate_id")
            or "cand-1"
        )
        affected_mat = (plan_wire.get("affected_material") or [{}])[0]
        lot_id = str(affected_mat.get("lot_id") or "DEMO-LOT-001")
        visit_id = str(affected_mat.get("visit_id") or "DEMO-VISIT-1")

        idem_seed = "|".join(
            [
                world_id,
                run_id,
                branch_id,
                plan_id,
                plan_digest,
                evidence_id,
                evidence_digest,
            ]
        )
        idempotency_key = (
            f"plan-apr-{hashlib.sha256(idem_seed.encode('utf-8')).hexdigest()[:24]}"
        )

        hitl_body = {
            "schema_version": "approval-request-create.v1",
            "idempotency_key": idempotency_key,
            "binding": {
                "action_type": "ActivateSchedule@v1",
                "directive_id": schedule_id,
                "directive_revision": schedule_revision,
                "action_proposal_id": proposal_id,
                "proposal_revision": schedule_revision,
                "recovery_plan_id": plan_id,
                "recovery_plan_content_digest": plan_digest,
                "schedule_candidate_id": cand_id,
                "target": schedule_id,
                "target_revision": schedule_revision,
                "target_scope": {
                    "target_id": schedule_id,
                    "lot_id": lot_id,
                },
                "world_id": world_id,
                "run_id": run_id,
                "branch_id": branch_id,
                "base_revision": source_digest,
                "expected_revision": source_digest,
                "decision_context_version": "1",
                "authority": {
                    "risk_class": "R3",
                    "policy_id": policy_res.policy_id,
                    "policy_version": policy_res.policy_version,
                    "action_id": "ActivateSchedule",
                    "action_version": 1,
                    "variant": policy_res.variant,
                    "authority_level": (
                        policy_res.authority_level.value
                        if policy_res.authority_level is not None
                        else "L3"
                    ),
                    "decision": policy_res.decision.value,
                    "reason_code": policy_res.reason_code,
                    "hard_human_required": True,
                    "dual_approval_required": bool(policy_res.dual_approval_required),
                    "required_approver_roles": ["MANUFACTURING_OPERATIONS"],
                    "required_approval_count": int(
                        policy_res.required_approval_count or 1
                    ),
                },
                "policy_version": policy_res.policy_version,
                "expires_at": expires_at,
                "idempotency_key": idempotency_key,
                "route_visit_id": visit_id,
                "operation_id": "activateSchedule",
            },
            "presentation": {
                "summary": f"Activate recovery schedule {schedule_id}@{schedule_revision} for {plan_id}",
                "reason": (
                    f"Validated candidate {cand_id} (evidence {evidence_id}) bound to "
                    f"source digest {source_digest}."
                ),
                "evidence_refs": [evidence_id, evidence_digest],
                "counter_evidence_refs": [],
                "alternatives": [cand_id, "keep-baseline"],
                "unknowns": [],
                "risk_summary": "L3 schedule activation requires human MANUFACTURING_OPERATIONS approval.",
                "reversibility": "COMPENSATABLE",
            },
        }

        corr_id = correlation_id_of(request)
        signer = actor_context_signer_from_environment()
        assertion = issue_session_actor_assertion(
            signer,
            auth,
            audience=HITL_AUDIENCE,
            world_id=world_id,
            run_id=run_id,
            branch_id=branch_id,
            correlation_id=corr_id,
            now=now,
        )
        tok_req = UrlRequest(
            bff_token_url,
            data=urlencode(
                {
                    "grant_type": "client_credentials",
                    "client_id": "cap-operations-bff",
                    "client_secret": bff_client_secret,
                    "scope": "hitl:approval:create",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(tok_req, timeout=5) as resp:  # noqa: S310 - configured internal IdP
            hitl_create_token = str(
                json.loads(resp.read().decode("utf-8"))["access_token"]
            )

        req = UrlRequest(
            f"{hitl_url.rstrip('/')}/internal/v1/approval-requests",
            data=json.dumps(hitl_body).encode("utf-8"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {hitl_create_token}",
                "X-Cap-Actor-Context": assertion,
                "X-Correlation-ID": corr_id,
            },
            method="POST",
        )
        try:
            with urlopen(req, timeout=10) as resp:  # noqa: S310 - configured internal HITL
                created = json.loads(resp.read().decode("utf-8"))
                return JSONResponse(jsonable_encoder(created), status_code=resp.status)
        except HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                err_body = json.loads(raw) if raw else {}
            except ValueError:
                err_body = {"detail": raw or exc.reason}
            return JSONResponse(jsonable_encoder(err_body), status_code=exc.code)
        except URLError as exc:
            return JSONResponse(
                {"error_code": "HITL_UNAVAILABLE", "message": str(exc.reason)},
                status_code=503,
            )

    return app


if __name__ == "__main__":
    import os

    import uvicorn

    uvicorn.run(
        "cap_demo_runtime.bff:create_app", host="0.0.0.0", port=8082, factory=True
    )
