"""The pre-execution conditions, one definition for the runner and the verifier.

This is the harness's own caution, not authorization: Automation and Core enforce the
real rules. The runner will not drive a step that can lead to a protected action
unless these conditions hold at that moment, and the verifier judges the same
conditions on the record, so a run cannot be driven further than it can be accepted.
Anything absent, mistyped or malformed counts as "not observed completely" and
refuses; nothing is assumed.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any, cast

ACTION_SET = ["DispatchLot", "PlaceLotOnHold"]
GENERATED = "GENERATOR_OUTPUT"
INCOMPLETE = "validation or approval was not observed completely"

Observed = Mapping[str, Mapping[str, Any]]


class _Incomplete(Exception):
    pass


def _dig(observed: Observed, step: str, *keys: str) -> Any:
    value: Any = observed.get(step)
    for key in keys:
        if not isinstance(value, Mapping) or key not in value:
            raise _Incomplete
        value = value[key]
    if value is None:
        raise _Incomplete
    return value


def _text(observed: Observed, step: str, *keys: str) -> str:
    value = _dig(observed, step, *keys)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise _Incomplete
    return value


def _flag(observed: Observed, step: str, *keys: str) -> bool:
    value = _dig(observed, step, *keys)
    if not isinstance(value, bool):
        raise _Incomplete
    return value


def _instant(observed: Observed, step: str, key: str) -> dt.datetime:
    value = _text(observed, step, key)
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        raise _Incomplete from None
    if parsed.tzinfo is None or parsed.utcoffset() != dt.timedelta(0):
        raise _Incomplete
    return parsed


def validation_problem(observed: Observed) -> str | None:
    """Why the observed plan validation cannot back an execution, if it cannot."""
    try:
        generator = _text(
            observed, "RECOVERY_PLAN", "plan", "generation", "generator_id"
        )
        checks = {
            "the plan is not a computed one": _text(
                observed, "RECOVERY_PLAN", "plan", "generation", "kind"
            )
            == GENERATED,
            "plan validation did not pass": _text(observed, "PLAN_VALIDATION", "result")
            == "VALID",
            "the validator is not independent of the planner": _text(
                observed, "PLAN_VALIDATION", "validator_identity"
            )
            != generator,
            "validation is not bound to this plan content": _text(
                observed, "PLAN_VALIDATION", "content_digest"
            )
            == _text(observed, "RECOVERY_PLAN", "plan", "content_digest"),
        }
    except _Incomplete:
        return INCOMPLETE
    return next((reason for reason, ok in checks.items() if not ok), None)


def approval_problem(observed: Observed, world_id: str) -> str | None:
    """Why the observed approval cannot back an execution, if it cannot.

    Time is judged separately (``currentness_problem``) so the verifier can judge the
    commands' own timestamps against the window instead of the wall clock.
    """
    try:
        human = (
            _flag(observed, "APPROVAL", "authentication", "authenticated")
            and bool(_text(observed, "APPROVAL", "authentication", "issuer"))
            and not _flag(observed, "APPROVAL", "automated")
        )
        listed = _dig(observed, "APPROVAL", "action_set")
        if not isinstance(listed, list):
            raise _Incomplete
        actions = [item for item in cast("list[Any]", listed) if isinstance(item, str)]
        if len(actions) != len(cast("list[Any]", listed)):
            raise _Incomplete
        plan_id = _text(observed, "RECOVERY_PLAN", "plan", "recovery_plan_id")
        digest = _text(observed, "RECOVERY_PLAN", "plan", "content_digest")
        checks = {
            "the actor is not an authenticated human": human,
            "self-approval": _text(observed, "APPROVAL", "approver_id")
            != _text(observed, "TRIAGE_PROPOSAL", "proposer_id"),
            "the approval or plan is for another world": _text(
                observed, "APPROVAL", "world_id"
            )
            == world_id
            and _text(observed, "RECOVERY_PLAN", "plan", "world_id") == world_id,
            "the proposal is not bound to the observed state revision": _text(
                observed, "TRIAGE_PROPOSAL", "state_revision"
            )
            == _text(observed, "CONTEXT", "twin_revision"),
            "the approval does not bind the exact proposal revision": _text(
                observed, "APPROVAL", "proposal_id"
            )
            == _text(observed, "TRIAGE_PROPOSAL", "proposal_id")
            and _text(observed, "APPROVAL", "proposal_revision")
            == _text(observed, "TRIAGE_PROPOSAL", "proposal_revision"),
            "the approval does not bind the exact plan version": _text(
                observed, "APPROVAL", "plan_id"
            )
            == plan_id
            and _text(observed, "APPROVAL", "plan_version") == digest,
            "the approved action set differs from the executed actions": sorted(actions)
            == ACTION_SET,
            "the approval never had a validity window": _instant(
                observed, "APPROVAL", "approved_at"
            )
            < _instant(observed, "APPROVAL", "expires_at"),
        }
    except _Incomplete:
        return INCOMPLETE
    return next((reason for reason, ok in checks.items() if not ok), None)


def currentness_problem(observed: Observed, at: dt.datetime) -> str | None:
    try:
        start = _instant(observed, "APPROVAL", "approved_at")
        end = _instant(observed, "APPROVAL", "expires_at")
    except _Incomplete:
        return INCOMPLETE
    return None if start <= at < end else "the approval is not current"


def refusal(observed: Observed, world_id: str, at: dt.datetime) -> str | None:
    """Why protected steps must not be driven at ``at``; ``None`` if they may."""
    return (
        validation_problem(observed)
        or approval_problem(observed, world_id)
        or currentness_problem(observed, at)
    )
