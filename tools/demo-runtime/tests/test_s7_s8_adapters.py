"""Unit tests for S7-S8 Automation Effect Ledger Core HTTP adapter and Vision BFF reader."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from hashlib import sha256
from typing import cast

import automation.submission
import httpx
import pytest
from automation.command import command_digest
from automation.model import (
    ActionBinding,
    Reason,
    ReconciliationFact,
    StateRevision,
    Submission,
    SubmitOutcome,
    SubmitStatus,
)
from automation.outcome import EffectRequest
from automation.revalidation import Ports, make_decision
from automation.submission import GuardedSubmitter
from cap_demo_runtime.automation_core_adapter import (
    HttpCoreCommandSubmitter,
    HttpCoreEffectReader,
)


def test_http_core_submitter_rejects_unapproved_command_type() -> None:
    submitter = HttpCoreCommandSubmitter("http://demo-core:8081")
    with pytest.raises(ValueError, match="PlaceLotOnHold"):
        submitter.submit({"command_type": "DispatchLot", "command_id": "c1"})


def test_http_core_submitter_and_effect_reader_roundtrip() -> None:
    cmd = {
        "command_id": "cmd-hold-1",
        "idempotency_key": "idem-hold-1",
        "command_type": "PlaceLotOnHold",
        "world_id": "DEMO-WORLD",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/commands":
            return httpx.Response(
                200,
                json={
                    "status": "ACCEPTED",
                    "outcome_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
                    "command_id": "cmd-hold-1",
                    "world_id": "DEMO-WORLD",
                },
            )
        if (
            request.method == "GET"
            and request.url.path == "/internal/v1/effects/cmd-hold-1"
        ):
            return httpx.Response(
                200,
                json={
                    "status": "ACCEPTED",
                    "outcome_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
                    "command_id": "cmd-hold-1",
                    "idempotency_key": "idem-hold-1",
                    "command_type": "PlaceLotOnHold",
                    "target_type": "Lot",
                    "target_id": "DEMO-LOT-001",
                    "world_id": "DEMO-WORLD",
                    "event_id": "evt-hold-1",
                    "command_digest": command_digest(cmd),
                },
            )
        if (
            request.method == "GET"
            and request.url.path == "/internal/v1/effects/cmd-missing"
        ):
            return httpx.Response(
                200,
                json={
                    "status": "NOT_FOUND",
                    "command_id": "cmd-missing",
                    "world_id": "DEMO-WORLD",
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    submitter = HttpCoreCommandSubmitter("http://demo-core:8081", http_client=client)
    outcome = submitter.submit(cmd)
    assert outcome.status is SubmitStatus.ACCEPTED
    assert outcome.outcome_id == "7c9e6679-7425-40de-944b-e07fc1f90ae7"

    reader = HttpCoreEffectReader("http://demo-core:8081", http_client=client)
    binding = ActionBinding(
        action_id="act-1",
        world_id="DEMO-WORLD",
        environment_id="DEMO",
        proposal_id="prop-1",
        proposal_revision="1",
        plan_id="plan-1",
        plan_digest="sha256:" + "a" * 64,
        plan_producer_id="scheduler-service",
        command_type="PlaceLotOnHold",
        command_version=1,
        target_type="Lot",
        target_id="DEMO-LOT-001",
        command_digest=command_digest(cmd),
        state_basis=(StateRevision("Lot", "DEMO-LOT-001", "lot-r1"),),
    )
    rec = reader.lookup(binding, "cmd-hold-1", "idem-hold-1")
    assert rec is not None
    assert rec.status == SubmitStatus.ACCEPTED.value
    assert rec.outcome_id == "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    assert rec.well_formed()

    missing = reader.lookup(binding, "cmd-missing", "idem-missing")
    assert missing is not None
    assert missing.status == "UNKNOWN"
    assert missing.well_formed()

    missing = reader.find(
        EffectRequest(
            action_id="act-missing",
            world_id="DEMO-WORLD",
            command_id="cmd-missing",
            idempotency_key="idem-missing",
            command_digest=command_digest(cmd),
            command_type="PlaceLotOnHold",
            target_type="Lot",
            target_id="DEMO-LOT-001",
            material_hold_id="hold-missing",
            hold_reason="defect detected",
        )
    )
    assert missing is not None
    assert missing.status == "NOT_FOUND"
    assert sha256(json.dumps(cmd, sort_keys=True).encode()).hexdigest()


# Core emits ``str(UUID)``; letters included so that case variants differ.
OUTCOME_ID = "3f2b8c1e-9a4d-4e7b-b1c6-5d0a2f8e9c47"

# --- fail-closed effect reads -------------------------------------------------

HOLD_COMMAND = {
    "command_id": "cmd-hold-2",
    "idempotency_key": "idem-hold-2",
    "command_type": "PlaceLotOnHold",
    "world_id": "DEMO-WORLD",
    "target": {"entity_type": "Lot", "entity_id": "DEMO-LOT-001"},
    "material_hold_id": "hold-2",
    "hold_reason": "defect detected",
}
HOLD_BINDING = ActionBinding(
    action_id="act-2",
    world_id="DEMO-WORLD",
    environment_id="DEMO",
    proposal_id="prop-2",
    proposal_revision="1",
    plan_id="plan-2",
    plan_digest="sha256:" + "a" * 64,
    plan_producer_id="scheduler-service",
    command_type="PlaceLotOnHold",
    command_version=1,
    target_type="Lot",
    target_id="DEMO-LOT-001",
    command_digest=command_digest(HOLD_COMMAND),
    state_basis=(StateRevision("Lot", "DEMO-LOT-001", "lot-r1"),),
)
# The two shapes of Core's GET /internal/v1/effects/{command_id}.
NOT_FOUND_BODY = {
    "status": "NOT_FOUND",
    "command_id": "cmd-hold-2",
    "world_id": "DEMO-WORLD",
}
ROW = {
    "outcome_id": OUTCOME_ID,
    "command_id": "cmd-hold-2",
    "command_type": "PlaceLotOnHold",
    "status": "ACCEPTED",
    "world_id": "DEMO-WORLD",
    "idempotency_key": "idem-hold-2",
    "target_type": "Lot",
    "target_id": "DEMO-LOT-001",
    "command_digest": HOLD_BINDING.command_digest,
    "event_id": "evt-hold-2",
}
# Fields a verifiable effect needs; the current Core route does not send them.
EVENT_FIELDS = {
    "event_type": "production.lot-held",
    "schema_version": 2,
    "material_hold_id": "hold-2",
    "reason": "defect detected",
}


def _without(body: Mapping[str, object], key: str) -> dict[str, object]:
    return {name: value for name, value in body.items() if name != key}


MALFORMED_BODIES: dict[str, object] = {
    "empty": {},
    "no-status": _without(ROW | EVENT_FIELDS, "status"),
    "accepted-only": {"status": "ACCEPTED"},
    "found-without-event": {"status": "FOUND"},
    "unknown-status": NOT_FOUND_BODY | {"status": "MAYBE"},
    "lowercase-not-found": NOT_FOUND_BODY | {"status": "not_found"},
    "bare-not-found": {"status": "NOT_FOUND"},
    "not-found-other-command": NOT_FOUND_BODY | {"command_id": "cmd-other"},
    "not-found-other-world": NOT_FOUND_BODY | {"world_id": "OTHER"},
    "not-found-with-event": NOT_FOUND_BODY | {"event_id": "evt-hold-2"},
    "row-without-event": _without(ROW, "event_id"),
    "row-null-event": ROW | {"event_id": None},
    "rejected-row": ROW | {"status": "REJECTED", "event_id": None},
    "rejected-with-event": ROW | EVENT_FIELDS | {"status": "REJECTED"},
    "other-command": ROW | EVENT_FIELDS | {"command_id": "cmd-other"},
    "other-world": ROW | EVENT_FIELDS | {"world_id": "OTHER"},
    "numeric-event-id": ROW | EVENT_FIELDS | {"event_id": 7},
    "string-schema-version": ROW | EVENT_FIELDS | {"schema_version": "2"},
    "no-event-type": ROW | _without(EVENT_FIELDS, "event_type"),
    "no-schema-version": ROW | _without(EVENT_FIELDS, "schema_version"),
    "no-digest": _without(ROW | EVENT_FIELDS, "command_digest"),
    "no-idempotency-key": _without(ROW | EVENT_FIELDS, "idempotency_key"),
    "current-core-row": ROW,
    "list-body": [NOT_FOUND_BODY],
    "not-json": b"<html>",
}


def _client(body: object) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(body, bytes):
            return httpx.Response(200, content=body)
        return httpx.Response(200, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _submit(
    body: object, monkeypatch: pytest.MonkeyPatch
) -> tuple[Submission, list[object]]:
    """Submit through the real guard with revalidation forced to allow, so that only
    the effect read can stop the send."""
    sent: list[object] = []

    class Spy:
        def submit(self, command: object) -> SubmitOutcome:
            sent.append(command)
            return SubmitOutcome(SubmitStatus.ACCEPTED, OUTCOME_ID)

    monkeypatch.setattr(
        automation.submission,
        "revalidate",
        lambda binding, content, ports, *, now: make_decision(
            [], binding, content, now
        ),
    )
    guard = GuardedSubmitter(
        Spy(),
        cast("Ports", None),
        effects=HttpCoreEffectReader(
            "http://demo-core:8081", http_client=_client(body)
        ),
    )
    return guard.submit(HOLD_BINDING, HOLD_COMMAND, now=datetime.now(UTC)), sent


@pytest.mark.parametrize("name", MALFORMED_BODIES)
def test_a_malformed_core_answer_never_permits_a_send(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, sent = _submit(MALFORMED_BODIES[name], monkeypatch)
    assert sent == [] and not result.sent
    assert result.decision.reasons[0] in (
        Reason.PRIOR_EFFECT_MALFORMED,
        Reason.PRIOR_EFFECT_UNAVAILABLE,
    )


def test_an_explicit_not_found_permits_one_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, sent = _submit(NOT_FOUND_BODY, monkeypatch)
    assert result.sent and len(sent) == 1


def test_a_complete_effect_is_found_and_not_resent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, sent = _submit(ROW | EVENT_FIELDS, monkeypatch)
    assert sent == [] and result.duplicate
    assert result.decision.reasons == (Reason.ALREADY_SUBMITTED,)


# --- fail-closed reconciliation -----------------------------------------------


def _lookup(body: object) -> ReconciliationFact | None:
    reader = HttpCoreEffectReader("http://demo-core:8081", http_client=_client(body))
    return reader.lookup(HOLD_BINDING, "cmd-hold-2", "idem-hold-2")


@pytest.mark.parametrize("status", ["ACCEPTED", "REJECTED", "CONFLICT"])
def test_a_terminal_core_row_reconciles_to_its_own_status(status: str) -> None:
    fact = _lookup(ROW | {"status": status})
    assert fact is not None and fact.well_formed() and fact.status == status


@pytest.mark.parametrize("body", [NOT_FOUND_BODY, ROW | {"status": "UNRESOLVED"}])
def test_absent_or_unresolved_stays_unknown(body: Mapping[str, object]) -> None:
    fact = _lookup(body)
    assert fact is not None and fact.well_formed() and fact.status == "UNKNOWN"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"status": "ACCEPTED"},
        ROW | {"status": "MAYBE"},
        ROW | {"status": ["ACCEPTED"]},
        _without(ROW, "status"),
        _without(ROW, "command_digest"),
        _without(ROW, "command_id"),
        {"status": "NOT_FOUND"},
    ],
)
def test_a_malformed_core_answer_resolves_nothing(
    body: Mapping[str, object],
) -> None:
    fact = _lookup(body)
    assert fact is None or not fact.well_formed()


# --- fail-closed command submission -------------------------------------------

# The identity part of Core's POST /v1/commands answer.
POSTED = {
    "command_id": "cmd-hold-2",
    "outcome_id": OUTCOME_ID,
    "world_id": "DEMO-WORLD",
}


def _guarded_post(
    code: int, body: object, monkeypatch: pytest.MonkeyPatch
) -> tuple[GuardedSubmitter, list[str]]:
    """The real guard, submitter and reader. Core's effect read keeps answering
    NOT_FOUND, so only the recorded POST outcome can stop a second send."""
    posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=NOT_FOUND_BODY)
        posts.append(request.url.path)
        if isinstance(body, bytes):
            return httpx.Response(code, content=body)
        return httpx.Response(code, json=body)

    monkeypatch.setattr(
        automation.submission,
        "revalidate",
        lambda binding, content, ports, *, now: make_decision(
            [], binding, content, now
        ),
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    reader = HttpCoreEffectReader("http://demo-core:8081", http_client=client)
    guard = GuardedSubmitter(
        HttpCoreCommandSubmitter("http://demo-core:8081", http_client=client),
        cast("Ports", None),
        reconciler=reader,
        effects=reader,
    )
    return guard, posts


UNRESOLVED_ANSWERS: dict[str, tuple[int, object]] = {
    "empty": (200, {}),
    "missing-status": (200, POSTED),
    "empty-status": (200, POSTED | {"status": ""}),
    "null-status": (200, POSTED | {"status": None}),
    "numeric-status": (200, POSTED | {"status": 1}),
    "list-status": (200, POSTED | {"status": ["ACCEPTED"]}),
    "unknown-status": (200, POSTED | {"status": "QUEUED"}),
    "lowercase-status": (200, POSTED | {"status": "accepted"}),
    "explicit-unresolved": (200, POSTED | {"status": "UNRESOLVED"}),
    "list-body": (200, [POSTED | {"status": "ACCEPTED"}]),
    "not-json": (200, b"<html>"),
    "no-content": (204, b""),
    "created-without-status": (201, POSTED),
    "redirect-claiming-accepted": (302, POSTED | {"status": "ACCEPTED"}),
}


# A valid status is not enough: the answer must be about the command that was sent.
for _status in ("ACCEPTED", "REJECTED", "CONFLICT"):
    _answer = POSTED | {"status": _status}
    for _name, _body in {
        "no-command-id": _without(_answer, "command_id"),
        "other-command-id": _answer | {"command_id": "cmd-other"},
        "no-world-id": _without(_answer, "world_id"),
        "other-world-id": _answer | {"world_id": "OTHER"},
        "no-outcome-id": _without(_answer, "outcome_id"),
        "null-outcome-id": _answer | {"outcome_id": None},
        "empty-outcome-id": _answer | {"outcome_id": ""},
        "blank-outcome-id": _answer | {"outcome_id": "  "},
        "numeric-outcome-id": _answer | {"outcome_id": 2},
    }.items():
        UNRESOLVED_ANSWERS[f"{_status}-{_name}"] = (200, _body)

# Strings that are not exactly what Core's ``str(outcome_id)`` produces. Several
# still parse as a UUID, so parsing alone is not enough.
NON_CANONICAL_OUTCOME_IDS = {
    "non-uuid": "out-2",
    "leading-space": f" {OUTCOME_ID}",
    "trailing-space": f"{OUTCOME_ID} ",
    "trailing-newline": f"{OUTCOME_ID}\n",
    "uppercase": OUTCOME_ID.upper(),
    "no-hyphens": OUTCOME_ID.replace("-", ""),
    "braced": f"{{{OUTCOME_ID}}}",
    "urn": f"urn:uuid:{OUTCOME_ID}",
    "misplaced-hyphen": OUTCOME_ID.replace("-", "") + "-",
    "truncated": OUTCOME_ID[:-1],
    "extra-digit": f"{OUTCOME_ID}0",
    "non-hex": f"g{OUTCOME_ID[1:]}",
}
for _status in ("ACCEPTED", "REJECTED", "CONFLICT"):
    for _name, _value in NON_CANONICAL_OUTCOME_IDS.items():
        UNRESOLVED_ANSWERS[f"{_status}-{_name}-outcome-id"] = (
            200,
            POSTED | {"status": _status, "outcome_id": _value},
        )


@pytest.mark.parametrize("name", UNRESOLVED_ANSWERS)
def test_an_unreadable_post_answer_is_unresolved_and_never_resent(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard, posts = _guarded_post(*UNRESOLVED_ANSWERS[name], monkeypatch)
    now = datetime.now(UTC)

    first = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)
    again = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)
    reconciled = guard.reconcile(HOLD_BINDING, HOLD_COMMAND, now=now)
    after = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)

    assert first.sent and first.outcome is not None
    assert first.outcome.status is SubmitStatus.UNRESOLVED
    assert reconciled.decision.reasons == (Reason.RECONCILIATION_UNRESOLVED,)
    for later in (again, reconciled, after):
        assert not later.sent and not later.duplicate
    assert after.decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)
    assert len(posts) == 1


@pytest.mark.parametrize("status", ["ACCEPTED", "REJECTED", "CONFLICT"])
def test_an_explicit_terminal_post_status_is_kept(
    status: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard, posts = _guarded_post(200, POSTED | {"status": status}, monkeypatch)

    result = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=datetime.now(UTC))

    assert result.outcome == SubmitOutcome(SubmitStatus(status), OUTCOME_ID)
    assert len(posts) == 1


@pytest.mark.parametrize("status", ["ACCEPTED", "REJECTED", "CONFLICT"])
@pytest.mark.parametrize(
    "outcome_id",
    [*NON_CANONICAL_OUTCOME_IDS.values(), None, 2],
    ids=[*NON_CANONICAL_OUTCOME_IDS, "null", "numeric"],
)
def test_a_terminal_row_without_a_canonical_outcome_id_resolves_nothing(
    status: str, outcome_id: object
) -> None:
    assert _lookup(ROW | {"status": status, "outcome_id": outcome_id}) is None


# --- HTTP refusals and failures -----------------------------------------------

# Core's HTTPException bodies (and FastAPI's own 422). It creates no CommandOutcome
# for them, so nothing in the body is an outcome identity.
REFUSAL_BODIES: dict[str, object] = {
    "detail-text": {"detail": "HITL approval required"},
    "detail-list": {"detail": [{"type": "dict_type", "loc": ["body"]}]},
    "no-detail": {},
    "stray-outcome-id": {"detail": "rejected", "outcome_id": OUTCOME_ID},
}


@pytest.mark.parametrize("code", [400, 401, 403, 409, 422])
@pytest.mark.parametrize("name", REFUSAL_BODIES)
def test_a_core_refusal_is_rejected_without_an_outcome_id(
    code: int, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard, posts = _guarded_post(code, REFUSAL_BODIES[name], monkeypatch)
    now = datetime.now(UTC)

    first = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)
    again = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)

    rejected = SubmitOutcome(SubmitStatus.REJECTED, None)
    assert first.sent and first.outcome == rejected
    assert not again.sent and again.duplicate and again.outcome == rejected
    assert len(posts) == 1


@pytest.mark.parametrize(
    ("code", "body"),
    [
        (400, b"<html>"),
        (403, b""),
        (409, ["not", "an", "object"]),
        (500, {"detail": "boom"}),
        (501, {"detail": "demo supports hold and dispatch commands only"}),
        (503, {"detail": "Core database unavailable"}),
    ],
)
def test_a_server_error_or_unreadable_refusal_is_unresolved_and_never_resent(
    code: int, body: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard, posts = _guarded_post(code, body, monkeypatch)
    now = datetime.now(UTC)

    first = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)
    again = guard.submit(HOLD_BINDING, HOLD_COMMAND, now=now)

    assert first.sent and first.outcome == SubmitOutcome(SubmitStatus.UNRESOLVED)
    assert not again.sent
    assert len(posts) == 1
