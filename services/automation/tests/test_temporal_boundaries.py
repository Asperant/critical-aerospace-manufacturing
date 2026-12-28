"""What the workflow module may load, the carried context, and the entrypoint."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from automation import VerificationPolicy
from automation.temporal_workflow import (
    ProtectedActionInput,
    _require_deadlines,
    workflow_id_for,
)
from automation.worker import build_worker, unavailable_bindings
from automation.workflow_context import ContextError, WorkflowContext
from doubles import build
from temporalio.converter import DataConverter

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
FORBIDDEN = (
    "automation.activities",
    "automation.gate",
    "automation.submission",
    "automation.revalidation",
    "automation.catalog",
    "automation.temporal_activities",
    "automation.worker",
    "cap_authority_policy",
    "cap_contracts",
    "jsonschema",
    "referencing",
)


def python(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
    return subprocess.run(
        [sys.executable, "-B", *arguments],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_workflow_module_loads_no_guard_policy_or_registry() -> None:
    done = python(
        "-c",
        "import sys, automation.temporal_workflow; print('\\n'.join(sys.modules))",
    )
    assert done.returncode == 0, done.stderr
    loaded = done.stdout.split()
    assert "automation.workflow" in loaded
    found = [
        m for m in loaded if any(m == f or m.startswith(f + ".") for f in FORBIDDEN)
    ]
    assert found == []


def test_the_public_names_still_resolve_from_the_package() -> None:
    done = python(
        "-c",
        "import automation; missing = [n for n in automation.__all__ "
        "if getattr(automation, n, None) is None]; print(missing)",
    )
    assert done.stdout.strip() == "[]", done.stderr


def test_the_existing_workflow_activity_import_is_preserved() -> None:
    done = python(
        "-c",
        "from automation.workflow import GuardActivities as old; "
        "from automation.activities import GuardActivities as new; "
        "assert old is new",
    )
    assert done.returncode == 0, done.stderr


def test_the_worker_entrypoint_refuses_to_start() -> None:
    done = python("-m", "automation.worker")
    assert done.returncode == 2
    assert "authenticated signalling" in done.stderr
    assert "HITL approval" in done.stderr
    assert "durable workflow" in unavailable_bindings()


@pytest.mark.parametrize(
    "changes",
    [{"task_queue": ""}, {"activities": None}, {"clock": None}],
    ids=["queue", "activities", "clock"],
)
def test_a_worker_needs_every_binding(changes: dict[str, Any]) -> None:
    arguments: dict[str, Any] = {
        "task_queue": "q",
        "activities": object(),
        "clock": lambda: NOW,
    }
    with pytest.raises(ValueError):
        build_worker(None, **(arguments | changes))  # pyright: ignore


def context(**changes: Any) -> WorkflowContext:
    fields: dict[str, Any] = {
        "world_id": "primary",
        "correlation_id": "corr-001",
        "causation_id": "cause-1",
        "trace_id": "trace-1",
        "utc_time": NOW,
    }
    return WorkflowContext(**(fields | changes))


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"causation_id": None},
        {"utc_time": None, "simulation_seconds": 0.0, "simulation_run_id": "run-1"},
    ],
    ids=["utc", "no-causation", "simulation"],
)
def test_a_context_survives_the_engine_converter_unchanged(
    changes: dict[str, Any],
) -> None:
    value = context(**changes)

    async def roundtrip() -> Any:
        payloads = await DataConverter.default.encode([value])
        return (await DataConverter.default.decode(payloads, [WorkflowContext]))[0]

    assert asyncio.run(roundtrip()) == value


@pytest.mark.parametrize(
    "changes",
    [
        {"world_id": " "},
        {"correlation_id": ""},
        {"trace_id": "a b"},
        {"causation_id": ""},
        {"utc_time": None},
        {"utc_time": NOW.replace(tzinfo=None)},
        {"utc_time": NOW.astimezone(timezone(timedelta(hours=3)))},
        {"simulation_seconds": 1.0, "simulation_run_id": "run-1"},
        {"utc_time": None, "simulation_seconds": 1.0},
        {"utc_time": None, "simulation_run_id": "run-1"},
        {
            "utc_time": None,
            "simulation_seconds": float("nan"),
            "simulation_run_id": "run-1",
        },
    ],
)
def test_a_malformed_context_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ContextError):
        context(**changes)


def test_the_engine_identity_separates_environment_world_and_action() -> None:
    case = build("place-hold")
    bindings = [
        case.binding,
        *(
            type(case.binding)(**(vars(case.binding) | {name: "other"}))
            for name in ("environment_id", "world_id", "action_id")
        ),
    ]
    assert len({workflow_id_for(b) for b in bindings}) == 4


def request(**changes: Any) -> ProtectedActionInput:
    case = build("place-hold")
    fields: dict[str, Any] = {
        "context": context(),
        "binding": case.binding,
        "command": case.command,
        "approval_timeout_seconds": 60.0,
        "verification": VerificationPolicy(1, ()),
        "activity_timeout_seconds": 30.0,
        "submit_timeout_seconds": 30.0,
    }
    return ProtectedActionInput(**(fields | changes))


@pytest.mark.parametrize(
    "field",
    ["approval_timeout_seconds", "activity_timeout_seconds", "submit_timeout_seconds"],
)
@pytest.mark.parametrize(
    "value", [1e300, 10**1000, 1e-300, 0, -1, True, "30", None, float("nan")]
)
def test_unrepresentable_timeout_is_refused_before_start(
    field: str, value: Any
) -> None:
    with pytest.raises(ValueError):
        request(**{field: value})


@pytest.mark.parametrize(
    "field",
    ["approval_timeout_seconds", "activity_timeout_seconds", "submit_timeout_seconds"],
)
def test_deadline_outside_utc_range_is_refused(field: str) -> None:
    value = request(**{field: 1e12})
    with pytest.raises(ValueError, match="UTC datetime range"):
        _require_deadlines(value, NOW)


def test_supported_deadlines_remain_valid() -> None:
    _require_deadlines(request(), NOW)


def test_simulation_clock_overflow_is_a_context_error() -> None:
    with pytest.raises(ContextError):
        context(utc_time=None, simulation_seconds=10**1000, simulation_run_id="run-1")
