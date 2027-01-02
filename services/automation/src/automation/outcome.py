"""Protected-action outcomes and effect verification (WP-AUTO-005).

Acknowledgement is not effect. ``classify`` turns what Core said about one send into
an ``AutomationOutcome``; ``verify_effect`` then asks the canonical side for the
effect itself, read-only, and only a Core event bound to this exact command plus a
matching Twin projection yields ``VERIFIED_SUCCESS``. A lost, late, missing,
ambiguous or contradicting answer is ``UNKNOWN_VERIFY_REQUIRED``: never success,
never a failure inferred from silence, and never a reason to send again. Nothing in
this module sends a command or mutates canonical state.

The two read ports are INTERNAL shapes. Core has no published effect-lookup surface
and the Twin's verification view has no published contract yet, so a real adapter
must map their producers onto these facts (see README); none ships here.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from automation.command import command_digest, snapshot
from automation.diagnostics import PendingBinding
from automation.model import (
    ActionBinding,
    MalformedRequest,
    SubmitOutcome,
    SubmitStatus,
    digest,
    ident,
)

LOG = logging.getLogger("automation.outcome")
OUTCOME_CONTRACT = "automation.outcome.v1"
MAX_ATTEMPTS = 10
MAX_DELAY_SECONDS = 300.0


class OutcomeState(StrEnum):
    """ARCH-INV-052's closed set, plus the non-terminal ``ACCEPTED`` stage."""

    ACCEPTED = "ACCEPTED"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    REJECTED = "REJECTED"
    FAILED_KNOWN = "FAILED_KNOWN"
    UNKNOWN_VERIFY_REQUIRED = "UNKNOWN_VERIFY_REQUIRED"
    CANCELED_BEFORE_EFFECT = "CANCELED_BEFORE_EFFECT"

    @property
    def terminal(self) -> bool:
        return self is not OutcomeState.ACCEPTED


class OutcomeReason(StrEnum):
    CORE_REJECTED = "CORE_REJECTED"
    CORE_IDENTITY_CONFLICT = "CORE_IDENTITY_CONFLICT"
    ACK_NOT_CONFIRMED = "ACK_NOT_CONFIRMED"
    EFFECT_CONTRACT_UNAVAILABLE = "EFFECT_CONTRACT_UNAVAILABLE"
    CORE_EFFECT_NOT_FOUND = "CORE_EFFECT_NOT_FOUND"
    CORE_EFFECT_UNAVAILABLE = "CORE_EFFECT_UNAVAILABLE"
    CORE_EFFECT_MALFORMED = "CORE_EFFECT_MALFORMED"
    EFFECT_IDENTITY_MISMATCH = "EFFECT_IDENTITY_MISMATCH"
    TWIN_PENDING = "TWIN_PENDING"
    TWIN_UNAVAILABLE = "TWIN_UNAVAILABLE"
    TWIN_MISMATCH = "TWIN_MISMATCH"
    TWIN_SUPERSEDED = "TWIN_SUPERSEDED"
    TWIN_UNSUPPORTED = "TWIN_UNSUPPORTED"
    TWIN_FACT_MALFORMED = "TWIN_FACT_MALFORMED"
    VERIFICATION_INTERRUPTED = "VERIFICATION_INTERRUPTED"
    REQUEST_INVALID = "REQUEST_INVALID"


# Real bindings this WP still lacks (docs/05; checked against it by a test). The
# first two are the canonical edges of WP-AUTO-005; the lookup is not an edge of it.
PENDING_BINDINGS = {
    "workflow effect-verification step": PendingBinding(
        "DN-AUTO-EXEC", "DEP-102", "COMPONENT_READY"
    ),
    "Twin verification view": PendingBinding(
        "DN-TWIN-VERIFY", "DEP-103", "INTEGRATION_READY"
    ),
    "Core canonical effect lookup": PendingBinding("DN-CORE-CMDEXEC", None, None),
}


class OutcomeBindingError(ValueError):
    """An outcome or fact does not belong to the request it is used with."""


@dataclass(frozen=True)
class ExpectedEffect:
    """The one Core event type whose contract says a command type took effect.

    ``aggregate_type`` is also the entity type the command must target. A supported
    effect carries the command's hold identity and reason, so both are required.
    """

    event_type: str
    schema_versions: tuple[int, ...]
    aggregate_type: str


# Only PlaceLotOnHold has a published Core event whose declared consumers include
# Automation verification (core.lot-held v1/v2). The other command types have none
# Automation may rely on, so they stay unverifiable rather than guessed.
EXPECTED_EFFECTS: Mapping[str, ExpectedEffect] = {
    "PlaceLotOnHold": ExpectedEffect("production.lot-held", (1, 2), "Lot"),
}


@dataclass(frozen=True)
class EffectRequest:
    """What one verification looks for, taken from the approved binding and command."""

    action_id: str
    world_id: str
    command_id: str
    idempotency_key: str
    command_digest: str
    command_type: str
    target_type: str
    target_id: str
    material_hold_id: str | None
    hold_reason: str | None = None

    def __post_init__(self) -> None:
        problem = request_problem(self)
        if problem is not None:
            raise MalformedRequest(problem)

    @classmethod
    def from_command(
        cls, binding: ActionBinding, command: Mapping[str, Any]
    ) -> EffectRequest:
        content = snapshot(command)
        if not isinstance(content, Mapping):
            raise MalformedRequest("/command")
        target = content.get("target")
        if not isinstance(target, Mapping):
            raise MalformedRequest("/command/target")
        hold = content.get("material_hold_id")
        found = (
            content.get("world_id"),
            content.get("command_type"),
            target.get("entity_type"),
            target.get("entity_id"),
        )
        if found != (
            binding.world_id,
            binding.command_type,
            binding.target_type,
            binding.target_id,
        ):
            raise MalformedRequest("/command")
        if command_digest(content) != binding.command_digest:
            raise MalformedRequest("/command/digest")
        for name in ("command_id", "idempotency_key"):
            if not ident(content.get(name)):
                raise MalformedRequest(f"/command/{name}")
        return cls(
            action_id=binding.action_id,
            world_id=binding.world_id,
            command_id=content["command_id"],
            idempotency_key=content["idempotency_key"],
            command_digest=binding.command_digest,
            command_type=binding.command_type,
            target_type=binding.target_type,
            target_id=binding.target_id,
            material_hold_id=hold,
            hold_reason=content.get("hold_reason"),
        )


def request_problem(request: EffectRequest) -> str | None:
    """Why a request cannot be verified, as a path; ``None`` when it can.

    A command type with a supported effect needs the published target type and
    the hold identity and reason. A type without one is not guessed at.
    """
    for name in (
        "action_id",
        "world_id",
        "command_id",
        "idempotency_key",
        "command_type",
        "target_type",
        "target_id",
    ):
        if not ident(getattr(request, name)):
            return f"/{name}"
    if not digest(request.command_digest):
        return "/command_digest"
    hold, reason = request.material_hold_id, request.hold_reason
    if hold is not None and not ident(hold):
        return "/material_hold_id"
    if reason is not None and (not isinstance(reason, str) or not reason):
        return "/hold_reason"
    expected = EXPECTED_EFFECTS.get(request.command_type)
    if expected is None:
        return None
    if request.target_type != expected.aggregate_type:
        return "/target_type"
    if hold is None:
        return "/material_hold_id"
    return "/hold_reason" if reason is None else None


@dataclass(frozen=True)
class AutomationOutcome:
    """One protected action's outcome, bound to its exact command identity.

    ``VERIFIED_SUCCESS`` is only constructible with a Core event and a Twin
    ``VERIFIED``; ``ACCEPTED`` carries no reason and only Core's ``ACCEPTED``; every
    other state carries at least one reason.
    """

    state: OutcomeState
    reasons: tuple[OutcomeReason, ...]
    action_id: str
    world_id: str
    command_id: str
    idempotency_key: str
    command_digest: str
    core_outcome: str | None = None
    core_event_id: str | None = None
    twin_status: str | None = None
    attempts: int = 0

    def __post_init__(self) -> None:
        for name in ("action_id", "world_id", "command_id", "idempotency_key"):
            if not ident(getattr(self, name)):
                raise ValueError(f"{name}: identifier required")
        if not digest(self.command_digest):
            raise ValueError("command_digest: sha256 digest required")
        if type(self.attempts) is not int or self.attempts < 0:
            raise ValueError("attempts: non-negative integer required")
        verified = self.state is OutcomeState.VERIFIED_SUCCESS
        if verified:
            if (
                self.reasons
                or not ident(self.core_event_id)
                or self.twin_status != "VERIFIED"
            ):
                raise ValueError(
                    "VERIFIED_SUCCESS needs a Core event and Twin VERIFIED"
                )
        elif self.state is OutcomeState.ACCEPTED:
            if self.reasons or self.core_outcome != "ACCEPTED":
                raise ValueError("ACCEPTED is Core's acceptance with no reason")
        elif not self.reasons:
            raise ValueError(f"{self.state.value} needs at least one reason")
        if self.state is OutcomeState.REJECTED and self.core_outcome != "REJECTED":
            raise ValueError("REJECTED needs Core's REJECTED outcome")

    @property
    def terminal(self) -> bool:
        return self.state.terminal

    @property
    def effect_verified(self) -> bool:
        return self.state is OutcomeState.VERIFIED_SUCCESS

    def record(self) -> dict[str, Any]:
        """Safe structured context: identifiers and codes, never a command payload."""
        return {
            "contract_version": OUTCOME_CONTRACT,
            "state": self.state.value,
            "terminal": self.terminal,
            "effect_verified": self.effect_verified,
            "reasons": [r.value for r in self.reasons],
            "action_id": self.action_id,
            "world_id": self.world_id,
            "command_id": self.command_id,
            "idempotency_key": self.idempotency_key,
            "command_digest": self.command_digest,
            "core_outcome": self.core_outcome,
            "core_event_id": self.core_event_id,
            "twin_status": self.twin_status,
            "attempts": self.attempts,
        }


def _outcome(
    request: EffectRequest,
    state: OutcomeState,
    reasons: tuple[OutcomeReason, ...],
    **fields: Any,
) -> AutomationOutcome:
    return AutomationOutcome(
        state,
        reasons,
        request.action_id,
        request.world_id,
        request.command_id,
        request.idempotency_key,
        request.command_digest,
        **fields,
    )


def classify(request: EffectRequest, sent: SubmitOutcome | None) -> AutomationOutcome:
    """The outcome Core's answer to one send supports, before any verification.

    ``ACCEPTED`` is durable acceptance only. Core's ``REJECTED`` is final and its
    idempotency ``CONFLICT`` is a known failure of this request. ``UNRESOLVED`` or no
    answer at all (a lost ACK) may still hide an effect: it needs verification.
    """
    status = sent.status if isinstance(sent, SubmitOutcome) else None
    if status is SubmitStatus.ACCEPTED:
        return _outcome(request, OutcomeState.ACCEPTED, (), core_outcome="ACCEPTED")
    if status is SubmitStatus.REJECTED:
        return _outcome(
            request,
            OutcomeState.REJECTED,
            (OutcomeReason.CORE_REJECTED,),
            core_outcome="REJECTED",
        )
    if status is SubmitStatus.CONFLICT:
        return _outcome(
            request,
            OutcomeState.FAILED_KNOWN,
            (OutcomeReason.CORE_IDENTITY_CONFLICT,),
            core_outcome="CONFLICT",
        )
    return _outcome(
        request,
        OutcomeState.UNKNOWN_VERIFY_REQUIRED,
        (OutcomeReason.ACK_NOT_CONFIRMED,),
        core_outcome=SubmitStatus.UNRESOLVED.value,
    )


@dataclass(frozen=True)
class CoreEffectFact:
    """What Core's canonical event stream reports for one command, if anything.

    The ``FOUND`` shape is the ``production.lot-held`` event (the only supported
    effect): identity, lot, hold id and reason are all required. So is the identity of
    the command Core recorded (``command_id``, ``idempotency_key``, ``command_digest``
    as ``automation.command.command_digest`` defines it, ``command_type``). The event
    does not carry it: an adapter must read it from Core's authoritative command
    record, never copy it from the request. ``NOT_FOUND`` carries none. Not finding
    an event proves nothing: publication may be late.
    """

    status: str
    event_id: str | None = None
    event_type: str | None = None
    schema_version: int | None = None
    world_id: str | None = None
    causation_id: str | None = None
    aggregate_type: str | None = None
    aggregate_id: str | None = None
    lot_id: str | None = None
    material_hold_id: str | None = None
    reason: str | None = None
    command_id: str | None = None
    idempotency_key: str | None = None
    command_digest: str | None = None
    command_type: str | None = None

    def well_formed(self) -> bool:
        identity = (
            self.event_id,
            self.event_type,
            self.world_id,
            self.causation_id,
            self.aggregate_type,
            self.aggregate_id,
            self.lot_id,
            self.material_hold_id,
            self.command_id,
            self.idempotency_key,
            self.command_type,
        )
        if self.status == "NOT_FOUND":
            rest = (self.schema_version, self.reason, self.command_digest)
            return all(v is None for v in (*identity, *rest))
        return (
            self.status == "FOUND"
            and all(ident(v) for v in identity)
            and digest(self.command_digest)
            and type(self.schema_version) is int
            and self.schema_version >= 1
            and isinstance(self.reason, str)
            and bool(self.reason)
        )


@dataclass(frozen=True)
class TwinEffectFact:
    """The Twin verification view's verdict on one Core event, bound to its ids."""

    event_id: str
    command_id: str
    world_id: str
    status: str

    def well_formed(self) -> bool:
        return (
            all(ident(v) for v in (self.event_id, self.command_id, self.world_id))
            and self.status in _TWIN_STATUSES
        )


_TWIN_STATUSES = frozenset(
    {"VERIFIED", "PENDING", "SUPERSEDED", "MISMATCH", "UNAVAILABLE", "UNSUPPORTED"}
)


class CoreEffectPort(Protocol):
    """Read-only lookup of the canonical Core event caused by one command."""

    def find(self, request: EffectRequest) -> CoreEffectFact | None: ...


class TwinEffectPort(Protocol):
    """Read-only check that the Twin projection reflects one Core event."""

    def verify(
        self, request: EffectRequest, effect: CoreEffectFact
    ) -> TwinEffectFact | None: ...


@dataclass(frozen=True)
class EffectPorts:
    core: CoreEffectPort
    twin: TwinEffectPort


@dataclass(frozen=True)
class VerificationPolicy:
    """Bounded read-only retries: ``delays_seconds[i]`` waits before attempt i + 2."""

    max_attempts: int
    delays_seconds: tuple[float, ...]

    def __post_init__(self) -> None:
        if (
            type(self.max_attempts) is not int
            or not 1 <= self.max_attempts <= MAX_ATTEMPTS
        ):
            raise ValueError(f"max_attempts: integer 1..{MAX_ATTEMPTS} required")
        if len(self.delays_seconds) != self.max_attempts - 1 or any(
            type(d) not in (int, float) or not 0 <= d <= MAX_DELAY_SECONDS
            for d in self.delays_seconds
        ):
            raise ValueError(
                f"delays_seconds: {self.max_attempts - 1} values in 0..{MAX_DELAY_SECONDS}"
            )


@dataclass(frozen=True)
class Attempt:
    """One read-only verification attempt: ``retry`` says whether asking again may help."""

    verified: bool
    retry: bool
    reasons: tuple[OutcomeReason, ...]
    core_event_id: str | None = None
    twin_status: str | None = None


def _fetch(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except Exception:
        return None


def _stop(reason: OutcomeReason, **fields: Any) -> Attempt:
    return Attempt(False, False, (reason,), **fields)


def _again(reason: OutcomeReason, **fields: Any) -> Attempt:
    return Attempt(False, True, (reason,), **fields)


def _bound(
    request: EffectRequest, expected: ExpectedEffect, fact: CoreEffectFact
) -> bool:
    return (
        fact.event_type == expected.event_type
        and fact.schema_version in expected.schema_versions
        and fact.aggregate_type == request.target_type
        and fact.world_id == request.world_id
        and fact.causation_id == request.command_id
        and fact.aggregate_id == request.target_id
        and fact.lot_id == request.target_id
        and fact.material_hold_id == request.material_hold_id
        and fact.reason == request.hold_reason
        and (
            fact.command_id,
            fact.idempotency_key,
            fact.command_digest,
            fact.command_type,
        )
        == (
            request.command_id,
            request.idempotency_key,
            request.command_digest,
            request.command_type,
        )
    )


_TWIN_STOPS = {
    "MISMATCH": OutcomeReason.TWIN_MISMATCH,
    "SUPERSEDED": OutcomeReason.TWIN_SUPERSEDED,
    "UNSUPPORTED": OutcomeReason.TWIN_UNSUPPORTED,
}


def prior_effect(
    request: EffectRequest, core: CoreEffectPort | None
) -> OutcomeReason | None:
    """What Core's event stream says about this command before it is (re)issued.

    ``None`` means the exact effect is there, so it must not be sent. Only
    ``CORE_EFFECT_NOT_FOUND`` permits a send; every other reason is unknown. A type
    with no entry in ``EXPECTED_EFFECTS`` is not read. A missing or unusable reader
    is ``CORE_EFFECT_UNAVAILABLE``.
    """
    expected = EXPECTED_EFFECTS.get(request.command_type)
    if expected is None:
        return OutcomeReason.EFFECT_CONTRACT_UNAVAILABLE
    if core is None:
        return OutcomeReason.CORE_EFFECT_UNAVAILABLE
    fact = _fetch(lambda: core.find(request))
    if fact is None:
        return OutcomeReason.CORE_EFFECT_UNAVAILABLE
    if not isinstance(fact, CoreEffectFact) or not fact.well_formed():
        return OutcomeReason.CORE_EFFECT_MALFORMED
    if fact.status == "NOT_FOUND":
        return OutcomeReason.CORE_EFFECT_NOT_FOUND
    if not _bound(request, expected, fact):
        return OutcomeReason.EFFECT_IDENTITY_MISMATCH
    return None


def verify_attempt(request: EffectRequest, ports: EffectPorts) -> Attempt:
    """Ask Core, then the Twin, once. Reads only; every unknown answer fails closed."""
    if request_problem(request) is not None:
        return _stop(OutcomeReason.REQUEST_INVALID)
    expected = EXPECTED_EFFECTS.get(request.command_type)
    if expected is None:
        return _stop(OutcomeReason.EFFECT_CONTRACT_UNAVAILABLE)
    core = _fetch(lambda: ports.core.find(request))
    if core is None:
        return _again(OutcomeReason.CORE_EFFECT_UNAVAILABLE)
    if not isinstance(core, CoreEffectFact) or not core.well_formed():
        return _stop(OutcomeReason.CORE_EFFECT_MALFORMED)
    if core.status == "NOT_FOUND":
        return _again(OutcomeReason.CORE_EFFECT_NOT_FOUND)
    if not _bound(request, expected, core):
        return _stop(OutcomeReason.EFFECT_IDENTITY_MISMATCH)
    event = core.event_id
    twin = _fetch(lambda: ports.twin.verify(request, core))
    if twin is None:
        return _again(OutcomeReason.TWIN_UNAVAILABLE, core_event_id=event)
    if not isinstance(twin, TwinEffectFact) or not twin.well_formed():
        return _stop(OutcomeReason.TWIN_FACT_MALFORMED, core_event_id=event)
    if (twin.event_id, twin.command_id, twin.world_id) != (
        event,
        request.command_id,
        request.world_id,
    ):
        return _stop(OutcomeReason.TWIN_FACT_MALFORMED, core_event_id=event)
    seen = {"core_event_id": event, "twin_status": twin.status}
    if twin.status == "VERIFIED":
        return Attempt(True, False, (), **seen)
    if twin.status == "PENDING":
        return _again(OutcomeReason.TWIN_PENDING, **seen)
    if twin.status == "UNAVAILABLE":
        return _again(OutcomeReason.TWIN_UNAVAILABLE, **seen)
    return _stop(_TWIN_STOPS[twin.status], **seen)


def verify_effect(
    prior: AutomationOutcome,
    request: EffectRequest,
    ports: EffectPorts,
    policy: VerificationPolicy,
    sleep: Callable[[float], None],
) -> AutomationOutcome:
    """Advance ``ACCEPTED`` or ``UNKNOWN_VERIFY_REQUIRED`` to its verified result.

    Read-only and bounded: at most ``policy.max_attempts`` lookups, never a send. The
    same call reconciles an earlier ``UNKNOWN_VERIFY_REQUIRED``. A final outcome is
    returned unchanged without touching a port, because an action closes in exactly
    one outcome. ``sleep`` is injected; a durable workflow should instead call
    ``verify_attempt`` from a timer-driven activity.
    """
    _require_same_action(prior, request)
    if prior.state not in _UNSETTLED:
        return prior
    if request_problem(request) is not None:
        invalid = _stop(OutcomeReason.REQUEST_INVALID)
        return conclude_attempt(prior, request, invalid, 0)
    if request.command_type not in EXPECTED_EFFECTS:
        no_contract = _stop(OutcomeReason.EFFECT_CONTRACT_UNAVAILABLE)
        return conclude_attempt(prior, request, no_contract, 0)
    last = Attempt(False, True, (OutcomeReason.VERIFICATION_INTERRUPTED,))
    done = 0
    for index in range(policy.max_attempts):
        if index:
            try:
                sleep(policy.delays_seconds[index - 1])
            except Exception:
                last = _stop(OutcomeReason.VERIFICATION_INTERRUPTED)
                break
        last = verify_attempt(request, ports)
        done = index + 1
        if last.verified or not last.retry:
            break
    result = conclude_attempt(prior, request, last, done)
    LOG.info(
        "effect verification %s",
        {
            k: result.record()[k]
            for k in ("action_id", "command_id", "state", "reasons")
        },
    )
    return result


_UNSETTLED = (OutcomeState.ACCEPTED, OutcomeState.UNKNOWN_VERIFY_REQUIRED)


def _require_same_action(prior: AutomationOutcome, request: EffectRequest) -> None:
    if (
        prior.action_id,
        prior.world_id,
        prior.command_id,
        prior.idempotency_key,
        prior.command_digest,
    ) != (
        request.action_id,
        request.world_id,
        request.command_id,
        request.idempotency_key,
        request.command_digest,
    ):
        raise OutcomeBindingError("outcome does not belong to this request")


def usable_attempt(request: EffectRequest, attempt: object) -> bool:
    """Whether ``attempt`` is a well-formed answer for ``request``.

    Flags must be real booleans and a verified answer needs a supported effect, a
    Core event, Twin ``VERIFIED`` and no reason, so nothing merely truthy succeeds.
    """
    if type(attempt) is not Attempt:
        return False
    reasons = attempt.reasons
    if (
        type(attempt.verified) is not bool
        or type(attempt.retry) is not bool
        or type(reasons) is not tuple
        or not all(isinstance(r, OutcomeReason) for r in reasons)
        or len(set(reasons)) != len(reasons)
        or not all(
            v is None or ident(v) for v in (attempt.core_event_id, attempt.twin_status)
        )
    ):
        return False
    if not attempt.verified:
        return bool(reasons)
    return (
        request.command_type in EXPECTED_EFFECTS
        and not reasons
        and not attempt.retry
        and attempt.core_event_id is not None
        and attempt.twin_status == "VERIFIED"
    )


def conclude_attempt(
    prior: AutomationOutcome, request: EffectRequest, last: Attempt, attempts: int
) -> AutomationOutcome:
    """The outcome the last verification attempt supports.

    ``prior`` must be this request's own outcome. A settled one is returned
    unchanged; a malformed attempt leaves the effect unknown.
    """
    _require_same_action(prior, request)
    if prior.state not in _UNSETTLED:
        return prior
    if not usable_attempt(request, last):
        last = _stop(OutcomeReason.VERIFICATION_INTERRUPTED)
    if last.verified:
        return _outcome(
            request,
            OutcomeState.VERIFIED_SUCCESS,
            (),
            core_outcome=prior.core_outcome,
            core_event_id=last.core_event_id,
            twin_status=last.twin_status,
            attempts=attempts,
        )
    return _outcome(
        request,
        OutcomeState.UNKNOWN_VERIFY_REQUIRED,
        last.reasons,
        core_outcome=prior.core_outcome,
        core_event_id=last.core_event_id,
        twin_status=last.twin_status,
        attempts=attempts,
    )


__all__ = [
    "EXPECTED_EFFECTS",
    "Attempt",
    "AutomationOutcome",
    "CoreEffectFact",
    "CoreEffectPort",
    "EffectPorts",
    "EffectRequest",
    "ExpectedEffect",
    "OUTCOME_CONTRACT",
    "OutcomeBindingError",
    "PENDING_BINDINGS",
    "OutcomeReason",
    "OutcomeState",
    "TwinEffectFact",
    "TwinEffectPort",
    "VerificationPolicy",
    "classify",
    "conclude_attempt",
    "request_problem",
    "usable_attempt",
    "verify_attempt",
    "verify_effect",
]
