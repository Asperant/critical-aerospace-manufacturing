"""Drive the checkpoint steps through a driver and record exactly what came back.

The harness never invents an observation, an approval or an identity. Without a real
driver nothing is executed. A formal stage also refuses to start unless every
preflight finding passes. A run directory is created once and never overwritten.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from cap_e2e.authorization import refusal
from cap_e2e.common import Status, canonical, now, redact, sha256
from cap_e2e.preflight import Finding, overall
from cap_e2e.scenario import Scenario

LOG = logging.getLogger("cap_e2e")


class Stage(StrEnum):
    DRY = "DRY"
    FORMAL_A = "FORMAL_A"
    FORMAL_B = "FORMAL_B"
    FORMAL_C = "FORMAL_C"


COMMON_STEPS = (
    "INIT_WORLD",
    "PROCESS_SOURCE_LOT",
    "INSPECTION_ARTIFACT",
    "VISION_OBSERVATION",
    "CONTEXT",
    "TRIAGE_PROPOSAL",
    "RECOVERY_PLAN",
    "PLAN_VALIDATION",
    "APPROVAL",
    "WORKFLOW",
    "HOLD_COMMAND",
    "HOLD_VERIFIED",
    "DISPATCH_COMMAND",
    "SIMULATED_EXECUTION",
    "TWIN_PROJECTION",
    "COMMAND_CENTER",
    "DUPLICATE_INPUT",
)
APPROVAL_NEGATIVES = ("STALE_APPROVAL", "REPLAYED_APPROVAL")
CLOSING_STEPS = ("ORACLE_NEGATIVE", "MUTATION_AUDIT", "TRACE")
PROTECTED_STEPS = frozenset(
    {"WORKFLOW", "HOLD_COMMAND", "DISPATCH_COMMAND", "DUPLICATE_INPUT"}
)
"""Steps that lead to protected actions: driven only under a current valid approval,
re-judged before each one. A duplicate is a second delivery of a protected command, so
it needs the first delivery to have happened (see ``FIRST_DELIVERY``)."""
FIRST_DELIVERY = frozenset({"HOLD_COMMAND", "DISPATCH_COMMAND"})
NO_CONTRACT = (
    "the driver has side effects and no cancellation or reconciliation contract "
    "exists, so it is not run"
)
CHECKPOINT_ID = "E2E-01"


def steps_for(stage: Stage) -> tuple[str, ...]:
    negatives = APPROVAL_NEGATIVES if stage in {Stage.DRY, Stage.FORMAL_C} else ()
    return (*COMMON_STEPS, *negatives, *CLOSING_STEPS)


class ProducerUnavailable(Exception):
    """The driver cannot reach a real producer for this step."""


@dataclass(frozen=True)
class StepContext:
    """What a driver may see. Evaluator expectations are deliberately absent."""

    scenario: Mapping[str, Any]
    stage: Stage
    world_id: str
    incident_correlation_id: str
    observed: Mapping[str, Mapping[str, Any]]
    timeout_s: int


@dataclass(frozen=True)
class Observation:
    data: dict[str, Any] = field(default_factory=lambda: {})
    correlation_id: str | None = None


class Driver(Protocol):
    @property
    def driver_id(self) -> str: ...

    @property
    def side_effects(self) -> bool:
        """Whether a call can change a real system. A driver that does is refused:
        a timed-out call cannot be cancelled or reconciled by this harness, so there
        is no safe way to run one yet (a later reviewed change must supply it)."""
        ...

    def perform(self, step: str, context: StepContext) -> Observation:
        """Observe one step. Raise ``TimeoutError`` or ``ProducerUnavailable``."""
        ...


REAL_DRIVERS: Mapping[str, Callable[[], Driver]] = {}
"""Drivers against real boundaries. Only their records can be accepted as formal."""


def _entry(step: str, status: Status, **values: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "step": step,
        "status": status.value,
        "failure_class": None,
        "detail": None,
        "started_at": None,
        "finished_at": None,
        "correlation_id": None,
        "data": {},
        "raw_file": None,
        "raw_sha256": None,
    }
    entry.update(values)
    return entry


def _bounded(driver: Driver, step: str, context: StepContext) -> Observation:
    """``perform`` with a hard wait bound (Item 67: no indefinite waits).

    On timeout the call is abandoned, not cancelled: it may still be acting and its
    effect is unknown. That is why a driver with side effects is not run at all
    (``NO_CONTRACT``) and why a run with an abandoned call can never be accepted.
    """
    result: list[Observation] = []
    failure: list[BaseException] = []

    def work() -> None:
        try:
            result.append(driver.perform(step, context))
        except BaseException as error:  # re-raised on the caller's thread
            failure.append(error)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(context.timeout_s)
    if worker.is_alive():
        raise TimeoutError
    if failure:
        raise failure[0]
    return result[0]


def _perform(
    driver: Driver, step: str, context: StepContext, raw: Path, index: int
) -> dict[str, Any]:
    started = now()
    try:
        observation = _bounded(driver, step, context)
        data = redact(observation.data)
        payload = canonical(data)
    except ProducerUnavailable:
        status, kind = Status.UNAVAILABLE, "PRODUCER_UNAVAILABLE"
    except TimeoutError:
        status, kind = Status.FAIL, "TIMEOUT"
    except Exception as error:  # a driver fault is recorded, never swallowed
        status, kind = Status.FAIL, f"DRIVER_ERROR:{type(error).__name__}"
    else:
        name = f"{index:02d}-{step}.json"
        (raw / name).write_bytes(payload)
        return _entry(
            step,
            Status.PASS,
            started_at=started,
            finished_at=now(),
            correlation_id=observation.correlation_id,
            data=data,
            raw_file=name,
            raw_sha256=sha256(payload),
        )
    # Exception text is not recorded: it can carry endpoints or credentials.
    return _entry(
        step, status, failure_class=kind, started_at=started, finished_at=now()
    )


@dataclass(frozen=True)
class RunIdentity:
    """Identities of what is being run. An unavailable one stays ``None``."""

    release: dict[str, Any] | None = None
    environment_id: str | None = None
    environment_manifest_sha256: str | None = None
    service_versions: list[dict[str, str]] | None = None
    contract_catalog: dict[str, Any] | None = None
    bindings_sha256: str | None = None
    runner_commit: str | None = None
    runner_tree_clean: bool | None = None
    checkpoint_spec: dict[str, Any] | None = None


def run_stage(
    stage: Stage,
    scenario: Scenario,
    findings: list[Finding],
    out: Path,
    *,
    driver: Driver | None,
    world_id: str | None,
    identity: RunIdentity,
    stage_timeout_s: int,
    approval_timeout_s: int,
    manual_interventions: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Run ``stage`` into a new directory ``out`` and return the written record."""
    out.mkdir(parents=True, exist_ok=False)
    raw = out / "raw"
    raw.mkdir()
    run_id = f"E2E-{stage.value}-{uuid.uuid4()}"
    incident = f"INC-{uuid.uuid4()}" if driver and world_id else None
    blocked = driver is None or world_id is None
    # Nothing runs against a wrong target; a formal stage also needs no gap at all.
    gate = overall(findings)
    if gate is Status.FAIL or (stage is not Stage.DRY and gate is not Status.PASS):
        blocked = True
    started = now()
    entries: list[dict[str, Any]] = []
    observed: dict[str, Mapping[str, Any]] = {}
    authorized = False
    note: str | None = None
    if driver is not None and getattr(driver, "side_effects", True) is not False:
        blocked, note = True, NO_CONTRACT
    for index, step in enumerate(steps_for(stage), start=1):
        reason: str | None = None
        passed = {e["step"] for e in entries if e["status"] == Status.PASS.value}
        if step in PROTECTED_STEPS and world_id is not None:
            reason = refusal(observed, world_id, dt.datetime.now(dt.UTC))
            if (
                reason is None
                and step == "DUPLICATE_INPUT"
                and not (passed >= FIRST_DELIVERY)
            ):
                reason = "there was no first protected delivery to repeat"
            authorized = authorized or reason is None
        # Approval negatives reuse the approval, so it must have been valid AND used
        # for real (the workflow ran, both first deliveries happened); otherwise a
        # replay would be the approval's first use.
        if step in APPROVAL_NEGATIVES and not (
            authorized and {"WORKFLOW"} | FIRST_DELIVERY <= passed
        ):
            reason = "the approval was not used for real before this attempt"
        unauthorized = reason is not None
        if (
            blocked
            or unauthorized
            or driver is None
            or world_id is None
            or incident is None
        ):
            entries.append(_entry(step, Status.NOT_EXECUTED, detail=note or reason))
            continue
        context = StepContext(
            scenario.document,
            stage,
            world_id,
            incident,
            dict(observed),
            approval_timeout_s if step == "APPROVAL" else stage_timeout_s,
        )
        entry = _perform(driver, step, context, raw, index)
        entries.append(entry)
        observed[step] = entry["data"]
        LOG.info(
            json.dumps(
                {
                    "run_id": run_id,
                    "correlation_id": incident,
                    "stage": stage.value,
                    "step": step,
                    "status": entry["status"],
                    "failure_class": entry["failure_class"],
                }
            )
        )
        # A formal run stops at the first failure; a dry run goes on to classify all,
        # except after a timeout, when the abandoned call may still be acting.
        if entry["status"] != Status.PASS.value and (
            stage is not Stage.DRY or entry["failure_class"] == "TIMEOUT"
        ):
            blocked = True
    statuses = {entry["status"] for entry in entries}
    disposition = (
        Status.FAIL
        if Status.FAIL.value in statuses
        else Status.PASS
        if statuses == {Status.PASS.value}
        else Status.NOT_EXECUTED
    )
    record: dict[str, Any] = {
        "schema": "cap.e2e-run-record/v1",
        "checkpoint_id": CHECKPOINT_ID,
        "run_id": run_id,
        "stage": stage.value,
        "driver_id": driver.driver_id if driver else None,
        "scenario": scenario.identity(),
        "release": identity.release,
        "environment_id": identity.environment_id,
        "environment_manifest_sha256": identity.environment_manifest_sha256,
        "service_versions": identity.service_versions,
        "contract_catalog": identity.contract_catalog,
        "world_id": world_id,
        "incident_correlation_id": incident,
        "bindings_sha256": identity.bindings_sha256,
        "checkpoint_spec": identity.checkpoint_spec,
        "runner_source": {
            "commit": identity.runner_commit,
            "tree_clean": identity.runner_tree_clean,
        },
        "timeouts": {"stage_s": stage_timeout_s, "approval_s": approval_timeout_s},
        "started_at": started,
        "finished_at": now(),
        "preflight": [item.to_dict() for item in findings],
        "steps": entries,
        "abandoned_calls": [
            e["step"] for e in entries if e["failure_class"] == "TIMEOUT"
        ],
        "manual_interventions": list(manual_interventions),
        "disposition": disposition.value,
    }
    body = json.dumps(record, indent=2, ensure_ascii=False).encode() + b"\n"
    (out / "record.json").write_bytes(body)
    (out / "record.sha256").write_text(sha256(body) + "\n", "utf-8")
    return record
