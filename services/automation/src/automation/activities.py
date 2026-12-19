"""Activities over the real gate, guard and effect check, on injected ports.

They run outside the workflow: this module loads the guard and the policy, which the
workflow module must not.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime
from typing import Any

from automation.command import CommandSchema
from automation.gate import ActionGate, GatePolicyPort, PolicyContextPort
from automation.model import ActionBinding, MalformedRequest, PolicyFact
from automation.outcome import Attempt, EffectPorts, EffectRequest, verify_attempt
from automation.revalidation import (
    ApprovalPort,
    PolicyPort,
    Ports,
    StateReader,
    ValidatorPort,
)
from automation.submission import CommandSubmitter, GuardedSubmitter
from automation.workflow import ApprovalRequester, SubmitReport

# The policy revisions answered during the current submit attempt.
_CHECKED: ContextVar[list[str] | None] = ContextVar("automation_checked", default=None)


class _KeepsApproval:
    """The guard's policy port; it can add the approval requirement, never drop it."""

    def __init__(self, inner: PolicyPort) -> None:
        self._inner = inner
        self.required: set[str] = set()

    def evaluate(self, binding: ActionBinding) -> PolicyFact | None:
        fact = self._inner.evaluate(binding)
        checked = _CHECKED.get()
        if checked is not None and isinstance(fact, PolicyFact) and fact.well_formed():
            checked.append(fact.policy_revision)
        if fact is None or binding.action_id not in self.required:
            return fact
        return replace(fact, human_approval_required=True)


class GuardActivities:
    """Activities over the real gate, guard and effect check, on injected ports.

    One instance shares one ``GuardedSubmitter``, so its process-local ledger
    covers every workflow that uses it. No port has a default.
    """

    def __init__(
        self,
        *,
        gate: ActionGate,
        policy_contexts: PolicyContextPort,
        command_schema: CommandSchema,
        state: StateReader,
        approvals: ApprovalPort,
        validator: ValidatorPort,
        submitter: CommandSubmitter,
        approval_requester: ApprovalRequester,
        effects: EffectPorts,
    ) -> None:
        ports = (gate, policy_contexts, command_schema, state, approvals, validator)
        ports += (submitter, approval_requester, effects)
        if any(port is None for port in ports):
            raise ValueError("every activity port must be bound")
        self._schema = command_schema
        self._policy = _KeepsApproval(GatePolicyPort(gate, policy_contexts))
        self._guard = GuardedSubmitter(
            submitter,
            Ports(command_schema, state, self._policy, approvals, validator),
        )
        self._requester = approval_requester
        self._effects = effects

    async def validate(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> PolicyFact | None:
        if self._schema.violations(command):
            raise MalformedRequest("/command")
        return self._policy.evaluate(binding)

    async def request_approval(self, binding: ActionBinding) -> str:
        return self._requester.request(binding)

    async def submit(
        self,
        binding: ActionBinding,
        command: Mapping[str, Any],
        *,
        approval_required: bool,
        now: datetime,
    ) -> SubmitReport:
        if approval_required:
            self._policy.required.add(binding.action_id)
        checked: list[str] = []
        token = _CHECKED.set(checked)
        try:
            submission = self._guard.submit(binding, command, now=now)
        finally:
            _CHECKED.reset(token)
        return SubmitReport(submission, checked[-1] if checked else None)

    async def verify(self, request: EffectRequest) -> Attempt:
        return verify_attempt(request, self._effects)


__all__ = ["GuardActivities"]
