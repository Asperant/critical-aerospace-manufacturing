"""WP-SEC-008 protected-action audit coverage verification (NFR-SEC-010, TEST-SEC-AUDIT).

Reads the automation service's read-only workflow history audit projection
(``automation.workflow-history.v1`` or ``automation.branch-workflow-history.v1``
records, as served by ``GET /v1/workflow-history`` or saved from it) and checks
that every protected action carries an audit record for each applicable item of
NFR-SEC-010:

Runs that are not TERMINAL yet are listed, not audited.

* ``binding`` - exact proposal/plan binding: proposal id and revision, plan id and
  digest, command digest, and a content digest that recomputes over the record;
* ``actor`` - who acted: every timeline transition names its actor kind, and an
  approved or rejected action names the deciding human;
* ``approval`` - the approval or rejection: an approval link with decision, record
  reference and binding digest for the same world and action. Required for every
  action unless its command type is declared automatic (``--automatic-command-type``,
  recorded in the report): an undeclared missing approval is a gap, never a pass.
  A run cancelled or expired before any decision has none to audit;
* ``command`` - once a command was sent: its outcome with command id, idempotency
  key and the same command digest;
* ``effect`` - once Core accepted the command, or its answer was lost: a terminal
  verification result. ``ACCEPTED`` and ``UNKNOWN_VERIFY_REQUIRED`` are not a recorded
  verification; ``VERIFIED_SUCCESS`` needs ``effect_verified``, a Core event and Twin
  ``VERIFIED``.

    python ci/scripts/protected_action_audit_coverage.py RECORDS.json --report OUT.json

The verdict is PASS only when at least one action was audited and every applicable
item is covered (100 %). Exit 0 on PASS, 1 otherwise, 2 on unreadable input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = REPO_ROOT / "services" / "automation" / "contracts" / "v1"
SCHEMAS = {
    "automation.workflow-history.v1": CONTRACTS
    / "automation-workflow-history.v1.schema.json",
    "automation.branch-workflow-history.v1": CONTRACTS
    / "automation-branch-workflow-history.v1.schema.json",
}
REPORT_SCHEMA = "cap.protected-action-audit-coverage/v1"
DIMENSIONS = ("binding", "actor", "approval", "command", "effect")
COVERED = "COVERED"
MISSING = "MISSING"
NOT_APPLICABLE = "NOT_APPLICABLE"
APPROVAL_DECISIONS = frozenset({"APPROVED", "REJECTED"})
VERIFIED_EFFECT_STATES = frozenset({"VERIFIED_SUCCESS", "FAILED_KNOWN"})
# The run ended before anyone decided: there is no approval or rejection to audit.
NO_DECISION_END_REASONS = frozenset({"CANCEL_REQUESTED", "APPROVAL_WAIT_EXPIRED"})


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("sha256:")
        and len(value) == 71
        and all(c in "0123456789abcdef" for c in value[7:])
    )


def content_digest(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "content_digest"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def contract_problems(record: Mapping[str, Any]) -> list[str]:
    schema_path = SCHEMAS.get(str(record.get("contract_version")))
    if schema_path is None:
        return [f"unknown contract {record.get('contract_version')!r}"]
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator: Any = jsonschema.Draft202012Validator(schema)
    errors: list[Any] = list(validator.iter_errors(dict(record)))
    messages = sorted(str(error.message)[:160] for error in errors)
    return [f"contract: {message}" for message in messages][:5]


def assess(
    record: Mapping[str, Any], automatic_command_types: frozenset[str]
) -> dict[str, Any]:
    """The five NFR-SEC-010 items of one protected action, each with its gaps."""
    problems: dict[str, list[str]] = {d: [] for d in DIMENSIONS}
    status: dict[str, str] = {}
    world, action = record.get("world_id"), record.get("action_id")

    # binding
    for field in ("proposal_id", "proposal_revision", "plan_id", "plan_producer_id"):
        if not _text(record.get(field)):
            problems["binding"].append(f"{field} missing")
    for field in ("plan_digest", "command_digest"):
        if not _digest(record.get(field)):
            problems["binding"].append(f"{field} is not a sha256 digest")
    if record.get("content_digest") != content_digest(record):
        problems["binding"].append("content_digest does not recompute")
    status["binding"] = MISSING if problems["binding"] else COVERED

    # approval
    link = record.get("approval_link")
    automatic = str(record.get("command_type")) in automatic_command_types
    if isinstance(link, Mapping):
        approval = cast("Mapping[str, Any]", link)
        if approval.get("decision") not in APPROVAL_DECISIONS:
            problems["approval"].append(f"decision {approval.get('decision')!r}")
        for field in ("approval_request_id", "approval_record_ref", "decided_at"):
            if not _text(approval.get(field)):
                problems["approval"].append(f"{field} missing")
        if not _digest(approval.get("binding_digest")):
            problems["approval"].append("binding_digest is not a sha256 digest")
        if approval.get("world_id") != world or approval.get("action_id") != action:
            problems["approval"].append("approval names another world or action")
        status["approval"] = MISSING if problems["approval"] else COVERED
    elif automatic or (
        record.get("outcome") is None
        and record.get("end_reason") in NO_DECISION_END_REASONS
    ):
        status["approval"] = NOT_APPLICABLE
    else:
        problems["approval"].append("no approval or rejection record")
        status["approval"] = MISSING

    # actor
    timeline = record.get("timeline")
    entries = cast("list[Any]", timeline) if isinstance(timeline, list) else []
    if not entries:
        problems["actor"].append("no timeline")
    for entry in entries:
        if not isinstance(entry, Mapping) or not _text(
            cast("Mapping[str, Any]", entry).get("actor_kind")
        ):
            problems["actor"].append("a transition names no actor")
            break
    if isinstance(link, Mapping) and not _text(
        cast("Mapping[str, Any]", link).get("decided_by")
    ):
        problems["actor"].append("the deciding human is not named")
    status["actor"] = MISSING if problems["actor"] else COVERED

    # command and effect
    raw_outcome = record.get("outcome")
    sent = (
        isinstance(raw_outcome, Mapping) or record.get("workflow_state") == "COMPLETED"
    )
    if not sent:
        status["command"] = status["effect"] = NOT_APPLICABLE
    elif not isinstance(raw_outcome, Mapping):
        problems["command"].append("the action completed without a command outcome")
        status["command"] = MISSING
        status["effect"] = MISSING
        problems["effect"].append("no outcome, so no effect verification")
    else:
        outcome = cast("Mapping[str, Any]", raw_outcome)
        for field in ("command_id", "idempotency_key", "state"):
            if not _text(outcome.get(field)):
                problems["command"].append(f"outcome {field} missing")
        if outcome.get("command_digest") != record.get("command_digest"):
            problems["command"].append(
                "outcome command_digest differs from the binding"
            )
        if outcome.get("world_id") != world or outcome.get("action_id") != action:
            problems["command"].append("outcome names another world or action")
        status["command"] = MISSING if problems["command"] else COVERED
        state = outcome.get("state")
        if outcome.get("core_outcome") not in ("ACCEPTED", None) or state in (
            "REJECTED",
            "CANCELED_BEFORE_EFFECT",
        ):
            status["effect"] = NOT_APPLICABLE
        else:
            if state not in VERIFIED_EFFECT_STATES:
                problems["effect"].append(f"no recorded verification result ({state})")
            if state == "VERIFIED_SUCCESS" and not (
                outcome.get("effect_verified") is True
                and _text(outcome.get("core_event_id"))
                and outcome.get("twin_status") == "VERIFIED"
            ):
                problems["effect"].append(
                    "VERIFIED_SUCCESS without effect_verified, Core event and Twin VERIFIED"
                )
            status["effect"] = MISSING if problems["effect"] else COVERED

    return {
        "workflow_id": record.get("workflow_id"),
        "run_id": record.get("run_id"),
        "world_id": world,
        "action_id": action,
        "command_type": record.get("command_type"),
        "contract_version": record.get("contract_version"),
        "dimensions": status,
        "problems": {d: p for d, p in problems.items() if p},
    }


def build_report(
    records: Sequence[Mapping[str, Any]],
    *,
    automatic_command_types: frozenset[str] = frozenset(),
    source: str,
    source_sha256: str,
    generated_at: str,
) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    in_flight: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for record in records:
        problems = contract_problems(record)
        key = (str(record.get("workflow_id")), str(record.get("run_id")))
        if key in seen:
            problems.append("duplicate workflow run")
        seen.add(key)
        if problems:
            rejected.append(
                {"workflow_id": key[0], "run_id": key[1], "problems": problems}
            )
            continue
        if record.get("observation") != "TERMINAL":
            in_flight.append({"workflow_id": key[0], "run_id": key[1]})
            continue
        actions.append(assess(record, automatic_command_types))
    coverage: dict[str, dict[str, Any]] = {}
    for dimension in DIMENSIONS:
        applicable = [
            a for a in actions if a["dimensions"][dimension] != NOT_APPLICABLE
        ]
        covered = sum(1 for a in applicable if a["dimensions"][dimension] == COVERED)
        coverage[dimension] = {
            "applicable": len(applicable),
            "covered": covered,
            "coverage": covered / len(applicable) if applicable else None,
        }
    gaps = [
        f"{a['workflow_id']}/{a['run_id']} {d}: {'; '.join(p)}"
        for a in actions
        for d, p in a["problems"].items()
    ]
    gaps += [
        f"{r['workflow_id']}/{r['run_id']}: {'; '.join(r['problems'])}"
        for r in rejected
    ]
    if not actions:
        gaps.append("no protected action was audited")
    return {
        "schema": REPORT_SCHEMA,
        "requirement": "NFR-SEC-010",
        "source": source,
        "source_sha256": source_sha256,
        "generated_at": generated_at,
        "automatic_command_types": sorted(automatic_command_types),
        "actions_audited": len(actions),
        "records_rejected": rejected,
        "in_flight_not_audited": in_flight,
        "coverage": coverage,
        "actions": actions,
        "gaps": gaps,
        "verdict": "PASS" if not gaps else "FAIL",
    }


def load_records(path: Path) -> list[dict[str, Any]]:
    """A list of records, one record, or a history API page (``items``)."""
    document: Any = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(document, dict) and "items" in document:
        document = cast("dict[str, Any]", document)["items"]
    if isinstance(document, dict):
        document = [cast("dict[str, Any]", document)]
    if not isinstance(document, list) or not all(
        isinstance(item, dict) for item in cast("list[Any]", document)
    ):
        raise ValueError("expected workflow history records")
    return cast("list[dict[str, Any]]", document)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="protected_action_audit_coverage")
    parser.add_argument("records", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument(
        "--automatic-command-type",
        action="append",
        default=[],
        help="a command type the authority policy executes without approval (L2)",
    )
    args = parser.parse_args(argv)
    try:
        records = load_records(args.records)
    except (OSError, ValueError) as exc:
        print(f"ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    report = build_report(
        records,
        automatic_command_types=frozenset(args.automatic_command_type),
        source=str(args.records),
        source_sha256=hashlib.sha256(args.records.read_bytes()).hexdigest(),
        generated_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    )
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    summary = ", ".join(
        f"{d} {v['covered']}/{v['applicable']}" for d, v in report["coverage"].items()
    )
    print(f"{report['verdict']}: {report['actions_audited']} action(s); {summary}")
    for gap in report["gaps"][:20]:
        print(f"  {gap}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
