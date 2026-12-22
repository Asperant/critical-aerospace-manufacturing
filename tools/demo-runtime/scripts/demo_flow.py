#!/usr/bin/env python3
"""Run the deterministic WP-DOC-004 hold scenario through the real Core API."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

from cap_demo_runtime.av_scenarios import (
    BRANCH_ID,
    CONSUMER_SCOPE,
    WORLD_ID,
    ScenarioFailure,
    _connect,
    _env_file,
    _http,
    _json_body,
    _nats_info,
    _state,
    _wait_for_rows,
)
from manufacturing_simulator import Kernel, ListPublisher, ScenarioEngine, fifo
from manufacturing_simulator.operations import (
    KINDS,
    EquipmentSpec,
    FacilityConfig,
    LotSpec,
    ObservationScope,
    OperationalFacility,
    RouteSpec,
    VisitSpec,
    scenario_config,
)
from manufacturing_simulator.serialization import (
    event_sequence_digest,
    final_state_digest,
)

LOT_ID = "DEMO-LOT-001"
CORRELATION_ID = "wp-doc-004-demo-hold"
COMMAND_ID = str(uuid5(NAMESPACE_URL, "cap-demo/WP-DOC-004/DEMO-LOT-001/hold"))
HOLD_ID = str(uuid5(NAMESPACE_URL, "cap-demo/WP-DOC-004/DEMO-LOT-001/material-hold"))
SIMULATOR_SEED = 4242


def _automation_dispatch_token() -> str:
    """Obtain the exact CHG-086 client token from the isolated local realm."""
    state_dir = Path(
        os.environ.get("CAP_PLATFORM_STATE_DIR", "~/.local/state/cap-platform")
    ).expanduser()
    credentials = _env_file(state_dir / "credentials.env")
    secret = credentials.get("CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET", "")
    if not secret:
        raise ScenarioFailure("authorized DispatchLot credential is unavailable")
    port = os.environ.get("CAP_KEYCLOAK_PORT", "28080")
    body = urlencode(
        {
            "grant_type": "client_credentials",
            "client_id": "cap-automation-dispatch",
            "client_secret": secret,
            "scope": "core:lot:dispatch",
        }
    ).encode("ascii")
    request = Request(
        f"http://127.0.0.1:{port}/realms/cap-platform/protocol/openid-connect/token",
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Host": "keycloak:8080",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            token_response = json.loads(response.read())
    except Exception as exc:
        raise ScenarioFailure("authorized DispatchLot token request failed") from exc
    token = token_response.get("access_token")
    if not isinstance(token, str) or not token:
        raise ScenarioFailure("authorized DispatchLot token is absent")
    return token


def _run_simulator() -> dict[str, Any]:
    """Generate the quality trigger with the real deterministic simulator kernel."""
    simulation_run_id = str(uuid4())
    branch_id = BRANCH_ID
    config = FacilityConfig(
        world_id=WORLD_ID,
        equipment=(EquipmentSpec("DEMO-CNC-01", ("ROUGH-MACHINING",)),),
        routes=(
            RouteSpec(
                "DEMO-ROUTE",
                "route-rev-1",
                (
                    VisitSpec(
                        "DEMO-VISIT-1",
                        "ROUGH-MACHINING",
                        ("DEMO-CNC-01",),
                        1,
                        inspect=True,
                        defect_per_mille=1000,
                    ),
                ),
            ),
        ),
        lots=(LotSpec(LOT_ID, "DEMO-ORDER-001", "DEMO-ROUTE", release_at=0),),
    )
    publisher = ListPublisher()
    facility = OperationalFacility(
        config,
        provider=fifo(),
        publisher=publisher,
        observation=ObservationScope(simulation_run_id, branch_id),
    )
    scenario = scenario_config(
        config,
        seed=SIMULATOR_SEED,
        horizon=100,
        scenario_id="wp-doc-004-showcase",
    )
    world = ScenarioEngine(KINDS).initialize(scenario)
    kernel = Kernel(world, facility.handlers())
    result = kernel.run_to_horizon(10_000)
    physical_view = facility.physical_view(
        result.now,
        simulation_run_id=simulation_run_id,
        branch_id=branch_id,
    )
    inspection = next(
        (event for event in publisher.events if event.kind == "INSPECTION_FAILED"),
        None,
    )
    if inspection is None:
        raise ScenarioFailure(
            "simulator did not produce the deterministic inspection anomaly"
        )
    return {
        "simulation_context": {
            "world_id": WORLD_ID,
            "simulation_run_id": simulation_run_id,
            "branch_id": branch_id,
        },
        "physical_view": asdict(physical_view),
        "scenario_id": scenario.scenario_id,
        "scenario_version": scenario.scenario_version,
        "seed": SIMULATOR_SEED,
        "correlation_id": world.correlation_id,
        "config_digest": config.digest(),
        "event_sequence_digest": event_sequence_digest(kernel.records()),
        "final_state_digest": final_state_digest(world),
        "termination": result.termination.value,
        "processed_events": result.processed,
        "simulation_time": result.now,
        "event": {
            "event_id": None,
            "event_ref": (
                f"{scenario.scenario_id}:{inspection.kind}:{inspection.time}"
            ),
            "event_type": inspection.kind,
            "time": inspection.time,
            "world_id": inspection.world_id,
            "correlation_id": inspection.correlation_id,
            "provenance": inspection.provenance,
            "attributes": dict(inspection.attributes),
        },
        "note": "The simulator operational-event contract has no event identity field; kernel sequence and replay digests are retained instead.",
    }


def _check(name: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def run() -> dict[str, Any]:
    with _connect(os.environ.get("CAP_AV_CORE_DSN") or _core_dsn()) as connection:
        before = _state(connection, LOT_ID)
    if before is None:
        raise ScenarioFailure(f"seeded demo lot is missing: {LOT_ID}")
    if before["held"]:
        raise ScenarioFailure(
            "demo lot is already held; run './tools/demo-runtime/demo.sh reset' first"
        )

    simulator = _run_simulator()
    if simulator["event"]["event_type"] != "INSPECTION_FAILED":
        raise ScenarioFailure("showcase trigger was not an inspection failure")

    status, raw = _http(
        f"http://127.0.0.1:{os.environ.get('CAP_CORE_PORT', '28081')}/v1/commands",
        method="POST",
        body={
            "command_type": "PlaceLotOnHold",
            "command_version": 1,
            "command_id": COMMAND_ID,
            "idempotency_key": CORRELATION_ID,
            "world_id": WORLD_ID,
            "correlation_id": CORRELATION_ID,
            "causation_id": simulator["event"]["event_ref"],
            "target": {"entity_type": "Lot", "entity_id": LOT_ID},
            "expected": {"expected_revision": before["revision"]},
            "hold_reason": "Simulator inspection anomaly — inspection-triggered controlled recovery",
            "material_hold_id": HOLD_ID,
        },
    )
    if status != 200:
        raise ScenarioFailure(
            f"Core command rejected at HTTP boundary: status={status}"
        )
    response = _json_body(raw, "Core command")
    if response.get("status") != "ACCEPTED" or response.get("command_id") != COMMAND_ID:
        raise ScenarioFailure(
            "Core command did not return the expected accepted identity"
        )
    event_id = str(response.get("event_id") or "")
    if not event_id:
        raise ScenarioFailure("Core accepted command without EventID")

    reached = _wait_for_rows(LOT_ID, event_id)
    with _connect(os.environ.get("CAP_AV_CORE_DSN") or _core_dsn()) as connection:
        after = _state(connection, LOT_ID)
        outcome = connection.execute(
            "SELECT outcome_id, command_id, status, world_id, correlation_id, "
            "effect_verification, error_code FROM core.command_outcome WHERE command_id=%s",
            (COMMAND_ID,),
        ).fetchone()
        command_record = connection.execute(
            "SELECT causation_id FROM core.command_idempotency WHERE command_id=%s",
            (COMMAND_ID,),
        ).fetchone()
    if after is None or outcome is None:
        raise ScenarioFailure("Core mutation did not leave a durable state/outcome")

    dispatch_command_id = str(
        uuid5(NAMESPACE_URL, "cap-demo/WP-DOC-004/DEMO-LOT-001/dispatch-after-hold")
    )
    dispatch_correlation = "wp-doc-004-demo-dispatch-after-hold"
    dispatch_status, dispatch_raw = _http(
        f"http://127.0.0.1:{os.environ.get('CAP_CORE_PORT', '28081')}/v1/commands",
        method="POST",
        body={
            "command_type": "DispatchLot",
            "command_version": 1,
            "command_id": dispatch_command_id,
            "idempotency_key": dispatch_correlation,
            "world_id": WORLD_ID,
            "correlation_id": dispatch_correlation,
            "target": {"entity_type": "Lot", "entity_id": LOT_ID},
            "expected": {"expected_revision": after["revision"]},
            "operation_id": "DEMO-VISIT-1",
            "resource_id": "DEMO-CNC-01",
        },
    )
    dispatch = _json_body(dispatch_raw, "Unauthenticated Core dispatch attempt")
    if dispatch_status != 401:
        raise ScenarioFailure(
            "unauthenticated Core dispatch did not fail at the HTTP boundary: "
            f"status={dispatch_status}"
        )
    with _connect(os.environ.get("CAP_AV_CORE_DSN") or _core_dsn()) as connection:
        dispatch_after = _state(connection, LOT_ID)
        dispatch_rows = connection.execute(
            "SELECT "
            "(SELECT count(*) FROM core.command_idempotency WHERE command_id=%s) "
            "AS idempotency_rows, "
            "(SELECT count(*) FROM core.command_outcome WHERE command_id=%s) "
            "AS outcome_rows, "
            "(SELECT count(*) FROM core.outbox WHERE event ->> 'causation_id'=%s) "
            "AS outbox_rows",
            (dispatch_command_id, dispatch_command_id, dispatch_command_id),
        ).fetchone()
    if dispatch_after is None or dispatch_rows is None:
        raise ScenarioFailure("Core state unavailable after denied dispatch")

    dispatch_token = _automation_dispatch_token()
    authorized_dispatch_status, authorized_dispatch_raw = _http(
        f"http://127.0.0.1:{os.environ.get('CAP_CORE_PORT', '28081')}/v1/commands",
        method="POST",
        body={
            "command_type": "DispatchLot",
            "command_version": 1,
            "command_id": dispatch_command_id,
            "idempotency_key": dispatch_correlation,
            "world_id": WORLD_ID,
            "correlation_id": dispatch_correlation,
            "target": {"entity_type": "Lot", "entity_id": LOT_ID},
            "expected": {"expected_revision": after["revision"]},
            "operation_id": "DEMO-VISIT-1",
            "resource_id": "DEMO-CNC-01",
        },
        headers={"Authorization": f"Bearer {dispatch_token}"},
    )
    authorized_dispatch = _json_body(
        authorized_dispatch_raw, "Authorized Core dispatch attempt"
    )
    with _connect(os.environ.get("CAP_AV_CORE_DSN") or _core_dsn()) as connection:
        authorized_dispatch_after = _state(connection, LOT_ID)
        authorized_dispatch_rows = connection.execute(
            "SELECT "
            "(SELECT count(*) FROM core.command_idempotency WHERE command_id=%s) "
            "AS idempotency_rows, "
            "(SELECT count(*) FROM core.command_outcome WHERE command_id=%s) "
            "AS outcome_rows, "
            "(SELECT count(*) FROM core.outbox WHERE event ->> 'causation_id'=%s) "
            "AS outbox_rows",
            (dispatch_command_id, dispatch_command_id, dispatch_command_id),
        ).fetchone()
    if authorized_dispatch_after is None or authorized_dispatch_rows is None:
        raise ScenarioFailure("Core state unavailable after authorized dispatch")

    outbox = reached["outbox"]
    event = outbox["event"]
    checks = [
        _check(
            "core_mutation",
            before["held"] is False and after["held"] is True,
            "false -> true hold state",
        ),
        _check(
            "simulator_trigger",
            simulator["event"]["provenance"] == "SIMULATION",
            "deterministic simulator emitted INSPECTION_FAILED",
        ),
        _check(
            "command_outcome",
            outcome["status"] == "ACCEPTED",
            "durable accepted Core outcome",
        ),
        _check(
            "simulator_causation",
            command_record is not None
            and command_record["causation_id"] == simulator["event"]["event_ref"],
            "Core command causation binds to the simulator trigger reference",
        ),
        _check(
            "transactional_outbox",
            outbox["publication_status"] == "PUBLISHED",
            "published outbox row",
        ),
        _check(
            "event_identity",
            outbox["event_id"] == event_id and outbox["causation_id"] == COMMAND_ID,
            "EventID and causation bind to CommandID",
        ),
        _check(
            "twin_projection",
            reached["twin_projection"]["source_event_id"] == event_id,
            "Twin source EventID matches",
        ),
        _check(
            "nats_delivery",
            reached["twin_applied_event"]["event_id"] == event_id,
            "Twin ledger contains EventID",
        ),
        _check(
            "twin_fresh",
            reached["twin_revision"] is not None
            and reached["twin_revision"]["status"] == "FRESH",
            "Twin projection revision is FRESH",
        ),
        _check(
            "dispatch_unauthorized_no_effect",
            dispatch_status == 401
            and dispatch_after == after
            and dispatch_rows["idempotency_rows"] == 0
            and dispatch_rows["outcome_rows"] == 0
            and dispatch_rows["outbox_rows"] == 0,
            "unauthenticated dispatch is rejected before Core reservation, outcome, state, or outbox writes",
        ),
        _check(
            "dispatch_active_hold",
            authorized_dispatch_status == 200
            and authorized_dispatch.get("status") == "REJECTED"
            and authorized_dispatch.get("error_code") == "ACTIVE_HOLD"
            and authorized_dispatch_after == after
            and authorized_dispatch_rows["idempotency_rows"] == 1
            and authorized_dispatch_rows["outcome_rows"] == 1
            and authorized_dispatch_rows["outbox_rows"] == 0,
            "exact authorized dispatch has a durable ACTIVE_HOLD rejection and no manufacturing effect",
        ),
    ]
    return {
        "schema": "cap.wp-doc-004.demo-context/v1",
        "source_main_sha": os.environ.get("CAP_DEMO_SOURCE_SHA", "unknown"),
        "runtime_mode": "REAL",
        "world_id": WORLD_ID,
        "branch_id": BRANCH_ID,
        "lot_id": LOT_ID,
        "simulator": simulator,
        "vision": {
            "integrated": False,
            "boundary": "optional secondary Vision→Core path is not used by the primary showcase",
            "reason": "primary deterministic simulator/Core/Twin/UI path remains isolated from optional Vision runtime availability",
        },
        "consumer_scope": CONSUMER_SCOPE,
        "command": {"id": COMMAND_ID, "response": response, "outcome": dict(outcome)},
        "dispatch": {
            "id": dispatch_command_id,
            "unauthenticated": {
                "http_status": dispatch_status,
                "response": dispatch,
                "core_rows": dict(dispatch_rows),
            },
            "http_status": authorized_dispatch_status,
            "response": authorized_dispatch,
            "core_rows": dict(authorized_dispatch_rows),
        },
        "core_before": before,
        "core_after": after,
        "outbox": {key: value for key, value in outbox.items() if key != "event"},
        "event": {
            key: event.get(key)
            for key in (
                "event_id",
                "event_type",
                "world_id",
                "correlation_id",
                "causation_id",
                "trace_id",
            )
        },
        "twin": reached,
        "nats": __import__("asyncio").run(_nats_info()),
        "checks": checks,
        "status": "PASS" if all(item["passed"] for item in checks) else "FAIL",
    }


def _core_dsn() -> str:
    from cap_demo_runtime.av_scenarios import _core_dsn as runtime_core_dsn

    return runtime_core_dsn()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        payload = run()
    except Exception as exc:
        payload = {
            "schema": "cap.wp-doc-004.demo-context/v1",
            "source_main_sha": os.environ.get("CAP_DEMO_SOURCE_SHA", "unknown"),
            "runtime_mode": "REAL",
            "status": "FAIL",
            "error": str(exc),
            "checks": [
                {"name": "scenario_execution", "passed": False, "detail": str(exc)}
            ],
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    for item in payload.get("checks", []):
        print(
            f"{'PASS' if item['passed'] else 'FAIL'}  {item['name']}: {item['detail']}"
        )
    if payload["status"] != "PASS":
        print(
            f"FAIL  scenario: {payload.get('error', 'scenario checks failed')}",
            file=sys.stderr,
        )
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
