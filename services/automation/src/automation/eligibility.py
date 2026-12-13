"""Execution eligibility of a recovery plan, decided at the Automation boundary.

FR-SCH-006: a ScheduleValidator failure keeps a plan from being execution-eligible.
FR-SCH-014: an AI-originated suggestion never bypasses validation. Both hold by one
rule with no exception: eligibility is a derived, point-in-time decision, never a field
a plan, a producer or a caller can set. The published ``scheduler.recovery-plan.v1``
says so itself ("a payload cannot activate, approve or execute itself"; eligibility
needs an independent validation bound to world, snapshot revision and candidate), so
no wire field is added here.

There is no origin parameter and no waiver: a plan from the Scheduler, an AI proposal,
a human edit or a fallback takes the same path, and only a trusted independent
``VALID`` fact bound to the exact plan makes it eligible. ``INCOMPLETE`` (a validator
that could not check everything), ``INVALID``, an absent, unavailable, malformed,
untrusted or mismatched fact, an expired or fixture plan and a bad clock are never
eligible. Which provider is trustworthy is a deployment fact: this package ships none
and invents no attestation.

A declared ``content_digest`` proves nothing about the content in front of the gate, and
a validation report bound to a digest only vouches for whatever produced that digest. The
digest rule is not part of the published contract, so this package neither knows nor
invents it. A plan is therefore eligible only if an injected ``PlanIntegrityPort`` proves
that this exact content matches its digest; none ships, so without one nothing is eligible
(``PLAN_INTEGRITY_UNVERIFIED``). The producer's digest and this gate's own internal
fingerprint of the evaluated content are kept apart: the fingerprint only lets a consumer
check that the plan it holds is the one that was judged (``covers``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, cast

from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import Registry

from automation.model import (
    INDEPENDENT,
    SELF_REPORT,
    ActionBinding,
    as_utc,
    ident,
    utc,
)
from automation.revalidation import fetch

LOG = logging.getLogger("automation.eligibility")
PLAN_CONTRACT = "scheduler.recovery-plan.v1"
GENERATOR_OUTPUT = "GENERATOR_OUTPUT"
VALID = "VALID"
INVALID = "INVALID"
INCOMPLETE = "INCOMPLETE"
_STATUSES = (VALID, INVALID, INCOMPLETE)


class Eligibility(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    NOT_ELIGIBLE = "NOT_ELIGIBLE"


class EligibilityReason(StrEnum):
    CLOCK_INVALID = "CLOCK_INVALID"
    PLAN_MALFORMED = "PLAN_MALFORMED"
    PLAN_SCHEMA_UNAVAILABLE = "PLAN_SCHEMA_UNAVAILABLE"
    PLAN_INTEGRITY_UNVERIFIED = "PLAN_INTEGRITY_UNVERIFIED"
    PLAN_NOT_GENERATOR_OUTPUT = "PLAN_NOT_GENERATOR_OUTPUT"
    PLAN_NOT_YET_VALID = "PLAN_NOT_YET_VALID"
    PLAN_EXPIRED = "PLAN_EXPIRED"
    VALIDATION_UNAVAILABLE = "VALIDATION_UNAVAILABLE"
    VALIDATION_MISSING = "VALIDATION_MISSING"
    VALIDATION_MALFORMED = "VALIDATION_MALFORMED"
    VALIDATION_BINDING_MISMATCH = "VALIDATION_BINDING_MISMATCH"
    VALIDATION_NOT_INDEPENDENT = "VALIDATION_NOT_INDEPENDENT"
    VALIDATION_NOT_VALID = "VALIDATION_NOT_VALID"
    VALIDATION_INCOMPLETE = "VALIDATION_INCOMPLETE"
    VALIDATION_TIME_INVALID = "VALIDATION_TIME_INVALID"


class PlanSchema(Protocol):
    def violations(self, plan: object) -> tuple[str, ...]:
        """Schema violations as JSON-pointer paths and keywords; empty means valid."""
        ...


class PlanIntegrityPort(Protocol):
    def verifies(self, plan: dict[str, Any]) -> bool:
        """True only if this exact content provably matches its ``content_digest``.

        The producer's digest rule is unpublished; an implementation needs a supported,
        trusted check. Anything but ``True`` leaves the plan not eligible.
        """
        ...


class RecoveryPlanSchema:
    """The published ``scheduler.recovery-plan.v1`` contract, hash-verified."""

    def __init__(self, validator: BoundaryValidator) -> None:
        self._validator = validator

    @classmethod
    def from_repo(cls, repo_root: Path) -> RecoveryPlanSchema:
        registry = Registry.load(repo_root / "packages" / "contracts" / "registry")
        return cls(BoundaryValidator(registry.get(PLAN_CONTRACT), repo_root))

    def violations(self, plan: object) -> tuple[str, ...]:
        try:
            self._validator.validate(plan, role="consumer")
        except ContractViolation as error:
            return error.violations or ("schema",)
        return ()


@dataclass(frozen=True)
class PlanValidationFact:
    """The independent validator's report for one plan, as the provider attests it.

    An internal port shape, not a published contract. ``origin`` is whatever the
    deployment's provider vouches for; nothing in the plan or the report can raise it.
    """

    status: str
    origin: str
    validator_id: str
    validator_version: str
    world_id: str
    snapshot_revision: str
    plan_id: str
    plan_content_digest: str
    recommended_candidate_id: str
    checked_at: datetime
    unverified: tuple[str, ...]

    def well_formed(self) -> bool:
        return (
            self.status in _STATUSES
            and self.origin in (INDEPENDENT, SELF_REPORT)
            and all(
                ident(value)
                for value in (
                    self.validator_id,
                    self.validator_version,
                    self.world_id,
                    self.snapshot_revision,
                    self.plan_id,
                    self.plan_content_digest,
                    self.recommended_candidate_id,
                )
            )
            and utc(self.checked_at)
            and isinstance(self.unverified, tuple)
            and all(ident(item) for item in self.unverified)
        )


class PlanValidationPort(Protocol):
    def validation(
        self, plan_id: str, content_digest: str
    ) -> PlanValidationFact | None:
        """The validator's current report for exactly this plan, or ``None``."""
        ...


@dataclass(frozen=True)
class EligibilityDecision:
    """A point-in-time decision, not a permission token: ask again at every use."""

    status: Eligibility
    reasons: tuple[EligibilityReason, ...]
    plan_id: str | None = None
    world_id: str | None = None
    content_digest: str | None = None
    recommended_candidate_id: str | None = None
    valid_until: datetime | None = None
    checked_at: datetime | None = None
    evaluated_fingerprint: str | None = None

    @property
    def eligible(self) -> bool:
        return self.status is Eligibility.ELIGIBLE

    def permits(self, binding: ActionBinding, *, now: datetime) -> bool:
        """True only if this decision is eligible, current and for exactly this action's plan."""
        return (
            self.eligible
            and utc(now)
            and self.valid_until is not None
            and now < self.valid_until
            and (binding.world_id, binding.plan_id, binding.plan_digest)
            == (self.world_id, self.plan_id, self.content_digest)
        )

    def covers(self, plan: object) -> bool:
        """True only if ``plan`` is, byte for byte, the content this decision judged."""
        return (
            self.eligible
            and self.evaluated_fingerprint is not None
            and fingerprint(plan) == self.evaluated_fingerprint
        )

    def record(self) -> dict[str, Any]:
        """Identifiers and codes only, never a payload value."""
        return {
            "status": self.status.value,
            "reasons": [r.value for r in self.reasons],
            "plan_id": self.plan_id,
            "world_id": self.world_id,
            "content_digest": self.content_digest,
            "recommended_candidate_id": self.recommended_candidate_id,
            "valid_until": None
            if self.valid_until is None
            else as_utc(self.valid_until).isoformat(),
            "checked_at": None
            if self.checked_at is None
            else as_utc(self.checked_at).isoformat(),
            "evaluated_fingerprint": self.evaluated_fingerprint,
        }


def fingerprint(plan: object) -> str | None:
    """This gate's own SHA-256 of canonical JSON; not the producer's ``content_digest``."""
    try:
        text = json.dumps(
            plan,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
    except (TypeError, ValueError):
        return None
    return "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()


def _decision(
    reasons: list[EligibilityReason],
    plan: dict[str, Any] | None,
    now: object,
) -> EligibilityDecision:
    checked = now if isinstance(now, datetime) and utc(now) else None
    ordered = tuple(dict.fromkeys(reasons))
    status = Eligibility.NOT_ELIGIBLE if ordered else Eligibility.ELIGIBLE
    decision = EligibilityDecision(
        status,
        ordered,
        plan["recovery_plan_id"] if plan else None,
        plan["world_id"] if plan else None,
        plan["content_digest"] if plan else None,
        plan["recommended_candidate_id"] if plan else None,
        datetime.fromisoformat(plan["valid_until"]) if plan and not ordered else None,
        checked,
        fingerprint(plan) if plan else None,
    )
    LOG.info(json.dumps(decision.record(), sort_keys=True))
    return decision


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if utc(parsed) else None


def _plan_reasons(plan: dict[str, Any], now: datetime) -> list[EligibilityReason]:
    found: list[EligibilityReason] = []
    generated = _moment(plan["generated_at"])
    until = _moment(plan["valid_until"])
    if generated is None or until is None or not generated < until:
        return [EligibilityReason.PLAN_MALFORMED]
    candidates = {c["candidate_id"] for c in plan["candidate_schedules"]}
    if plan["recommended_candidate_id"] not in candidates:
        found.append(EligibilityReason.PLAN_MALFORMED)
    if plan["generation"]["kind"] != GENERATOR_OUTPUT:
        found.append(EligibilityReason.PLAN_NOT_GENERATOR_OUTPUT)
    if now < generated:
        found.append(EligibilityReason.PLAN_NOT_YET_VALID)
    if now >= until:
        found.append(EligibilityReason.PLAN_EXPIRED)
    return found


def _validation_reasons(
    plan: dict[str, Any], fact: PlanValidationFact, now: datetime
) -> list[EligibilityReason]:
    found: list[EligibilityReason] = []
    if (
        fact.world_id,
        fact.plan_id,
        fact.plan_content_digest,
        fact.snapshot_revision,
        fact.recommended_candidate_id,
    ) != (
        plan["world_id"],
        plan["recovery_plan_id"],
        plan["content_digest"],
        plan["source_snapshot"]["snapshot_revision"],
        plan["recommended_candidate_id"],
    ):
        found.append(EligibilityReason.VALIDATION_BINDING_MISMATCH)
    if (
        fact.origin != INDEPENDENT
        or fact.validator_id == plan["generation"]["generator_id"]
    ):
        found.append(EligibilityReason.VALIDATION_NOT_INDEPENDENT)
    if fact.status == INVALID:
        found.append(EligibilityReason.VALIDATION_NOT_VALID)
    elif fact.status == INCOMPLETE or fact.unverified:
        found.append(EligibilityReason.VALIDATION_INCOMPLETE)
    generated = _moment(plan["generated_at"])
    if fact.checked_at > now or (generated is not None and fact.checked_at < generated):
        found.append(EligibilityReason.VALIDATION_TIME_INVALID)
    return found


def _schema_problem(schema: PlanSchema, plan: object) -> EligibilityReason | None:
    """A reason if the schema port faults or answers badly or finds violations."""
    try:
        found = schema.violations(plan)
    except Exception:
        return EligibilityReason.PLAN_SCHEMA_UNAVAILABLE
    if not isinstance(found, tuple | list) or not all(
        isinstance(item, str) for item in cast("list[Any]", list(found))
    ):
        return EligibilityReason.PLAN_SCHEMA_UNAVAILABLE
    return EligibilityReason.PLAN_MALFORMED if found else None


def _integrity_verified(integrity: PlanIntegrityPort, plan: dict[str, Any]) -> bool:
    """Only an explicit ``True`` from the port, on a private copy, counts."""
    try:
        return integrity.verifies(copy.deepcopy(plan)) is True
    except Exception:
        return False


def decide_eligibility(
    plan: object,
    schema: PlanSchema,
    integrity: PlanIntegrityPort,
    validations: PlanValidationPort,
    *,
    now: datetime,
) -> EligibilityDecision:
    """Whether ``plan`` may be treated as execution-eligible right now; never raises.

    The plan is copied once as JSON data, checked against the published contract, read,
    proven to match its digest by the integrity port, and only then is a validation fact
    asked for. A fault or a bad answer from any port is a stable NOT_ELIGIBLE reason.
    """
    if not isinstance(now, datetime) or not utc(now):
        return _decision([EligibilityReason.CLOCK_INVALID], None, None)
    try:
        copied: object = json.loads(json.dumps(plan, allow_nan=False))
    except (TypeError, ValueError):
        return _decision([EligibilityReason.PLAN_MALFORMED], None, now)
    if not isinstance(copied, dict):
        return _decision([EligibilityReason.PLAN_MALFORMED], None, now)
    if problem := _schema_problem(schema, copy.deepcopy(copied)):
        return _decision([problem], None, now)
    if not _readable(cast("dict[str, Any]", copied)):
        return _decision([EligibilityReason.PLAN_MALFORMED], None, now)
    document = cast("dict[str, Any]", copied)
    if reasons := _plan_reasons(document, now):
        return _decision(reasons, document, now)
    if not _integrity_verified(integrity, document):
        return _decision([EligibilityReason.PLAN_INTEGRITY_UNVERIFIED], document, now)
    fact, failure = fetch(
        lambda: validations.validation(
            document["recovery_plan_id"], document["content_digest"]
        )
    )
    if fact is None:
        reason = (
            EligibilityReason.VALIDATION_UNAVAILABLE
            if failure is not None
            else EligibilityReason.VALIDATION_MISSING
        )
        return _decision([reason], document, now)
    if not isinstance(fact, PlanValidationFact) or not fact.well_formed():
        return _decision([EligibilityReason.VALIDATION_MALFORMED], document, now)
    return _decision(_validation_reasons(document, fact, now), document, now)


def _readable(plan: dict[str, Any]) -> bool:
    """The few fields this gate reads exist with the types it relies on."""
    try:
        candidates = cast("list[Any]", plan["candidate_schedules"])
        return (
            all(
                ident(plan[key])
                for key in (
                    "recovery_plan_id",
                    "world_id",
                    "content_digest",
                    "recommended_candidate_id",
                )
            )
            and isinstance(plan["generated_at"], str)
            and isinstance(plan["valid_until"], str)
            and isinstance(plan["generation"]["kind"], str)
            and ident(plan["generation"]["generator_id"])
            and ident(plan["source_snapshot"]["snapshot_revision"])
            and isinstance(candidates, list)
            and all(
                isinstance(c, dict)
                and ident(cast("dict[str, Any]", c).get("candidate_id"))
                for c in candidates
            )
        )
    except (KeyError, TypeError):
        return False
