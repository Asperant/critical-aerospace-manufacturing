# Automation: pre-execution revalidation, ActionCatalog and gate (WP-AUTO-003, WP-AUTO-004)

An importable activity boundary: `automation.revalidation_activity(payload, ports, now=...)`
and `automation.GuardedSubmitter`. It is **not** a service, endpoint, Temporal workflow or
health server, and no real adapter is bound (`automation.capabilities()` says so).

## Use

`revalidation_activity({"binding": {...}, "command": {...}}, ports, now=utc_instant)`
returns a record: `ALLOWED`, `DENIED` or `UNAVAILABLE`, reason codes, `action_id`,
`world_id`, `command_id`, `correlation_id`. Only `ALLOWED` permits a send, and it is a
point-in-time decision: no token is issued, and the next protected submission, a retry
or a step after a wait revalidates again. `GuardedSubmitter.submit(binding, command,
now=...)` is the only send path; it revalidates and then hands the **unchanged** command
to the injected `CommandSubmitter`. The caller passes the clock (UTC, timezone-aware).

Checks, in order, stopping at the first failing group: clock; command against the
published `core.operational-command.v1` schema (read through the contract registry,
Core code is not imported); command type/version/target/world and content digest equal
the approved action; current state of the primary world and environment (revisions in
`state_basis` equal current, command `expected` fields still hold); policy decision;
human approval (when policy requires it) bound to world, proposal id and revision, plan
id and digest and this `action_id`, authenticated, not automated, not self-approved,
inside its validity window; independent validator report bound to world, plan, digest and
the same state basis. Absent, unavailable, malformed or unknown facts never allow. Expiry
is never a substitute for current state. Core still enforces revisions atomically.

## Identity

`action_id` is an internal orchestration binding. Core's command schema has no such field,
so it is never injected and never treated as `command_id` or `idempotency_key`. Per action
the guard pins `(command_id, idempotency_key, content digest)`; the same action with other
content, or another action reusing an id or key, is `IDENTITY_CONFLICT`. The ledger is
process-local; durability is Core's idempotency and the workflow's.

## Snapshot

`submit` copies the caller's command once, before any check; identity, schema, digest,
every provider call and the send use that one JSON copy. Changing the caller's object
or what a provider returns afterwards cannot change what is sent.

## Uncertain outcomes

A timeout, an exception or an unrecognised answer is `UNRESOLVED`, never success. The
same action then stays blocked (`PRIOR_ATTEMPT_UNRESOLVED`): there is no retry flag and
fresh state or approval is not proof that the first request did not commit. Only
`GuardedSubmitter.reconcile` can resolve it, from a `ReconciliationPort` result bound to
the exact world, command id, idempotency key and content digest and carrying a terminal
Core outcome (`ACCEPTED`, `REJECTED`, `CONFLICT`). That outcome is recorded and returned
as a historical duplicate (`duplicate=True`, `sent=False`, decision `ALREADY_SUBMITTED`,
never allowed); nothing is re-sent. No port, an unavailable, malformed, mismatched or
`UNKNOWN` answer leaves the action blocked. Re-sending needs a new action identity from
the workflow. `ACCEPTED` is Core's durable acceptance; effect verification stays
`NOT_VERIFIED` (a later WP). Cancelling a caller does not undo an accepted effect.

## ActionCatalog and authorization gate (WP-AUTO-004, FR-AUTO-012/013)

`DEFAULT_CATALOG` is the closed set of actions this package will hand to Core: only an
action that has both a `HITL-AUTHORITY` classification (`cap_authority_policy`) and a
typed Core v1 command (`PlaceLotOnHold`, `ReleaseMaterialHold`,
`CreateMaintenanceWorkOrder`, `DispatchLot`). It holds no risk level, approval rule or permission of
its own, is fixed at construction, and finds a command only by its exact type and
integer version. Everything else is `NOT_SUPPORTED`.

Under CHG-086, `DispatchLot@v1` defaults to `UNCLASSIFIED`/`DENIED`; only
`ROUTINE_ACTIVE_VALIDATED_SCHEDULE` can be L2 `AUTO_ALLOWED` after all seven
deterministic gates pass. Cataloguing the command does not provide those facts or
grant `core.lot.dispatch` to a service identity.

`ActionGate.decide` asks the real `AuthorityPolicy` and returns `PERMITTED` (policy
`AUTO_ALLOWED`), `APPROVAL_REQUIRED` (`HUMAN_REQUIRED`) or `DENIED`. It cannot grant an
approval: the guard still needs a real human, authenticated, non-self approval fact.
Break-glass, dual approval, a contradictory or faulty policy answer and a malformed
context all deny. `GatePolicyPort` puts the gate on the guard's `PolicyPort`. The
requester supplies no authority claim; variant, world type and the Level 2 gates come
from a `PolicyContextPort`, which has **no default implementation** here.

Known gaps, not guessed: the policy classifies actions that have no Core v1 command
(`IsolateMachine`, `ReleaseMachineIsolation`, `ActivateSchedule`, `UpdateLotPriority`,
`ExecuteApprovedReworkDirective`). The canonical metadata that has no published value
(permission, timeout, retry, compensation, expected events) is absent rather than
defaulted. Approval persistence, identity authentication and the context provider belong
to their owners. Until the context provider binds authenticated Core, Simulator,
Scheduler and policy facts, the guarded dispatch path remains denied.

## Not bound yet (`automation.capabilities()`)

The policy, approval, validator and reconciliation facts are **internal ports**, not
published contracts, and the Scheduler's own validation report is producer-only and never
counts as independent. Which approvals a protected action needs comes from
`AuthorityPolicy` through the gate, not from this package. Canonical edges of WP-AUTO-003 still unbound (checked
against docs/05 by a test): DEP-096 DN-AI-ACTCON and DEP-097 DN-CORE-CMDCON
(CONTRACT_READY), DEP-098 DN-CORE-CMDEXEC, DEP-099 DN-HITL-APPROVAL and DEP-100
DN-AUTO-DURABLE (INTEGRATION_READY), DEP-101 DN-SCH-PLANCON (CONTRACT_READY). Also
absent, and not edges of this WP: the independent plan validator (DN-SCH-VALID), the
trusted policy-context provider and a canonical reconciliation lookup.
The tests use test doubles and are development evidence only, not AV-SCEN-04 acceptance.

Run: `python -m pytest -c services/automation/pyproject.toml services/automation/tests`.

## Execution eligibility (WP-VALID-002, FR-SCH-006 / FR-SCH-014)

`decide_eligibility(plan, schema, integrity, validations, now=utc)` says whether a recovery plan may be
treated as execution-eligible right now. Eligibility is a derived decision, never a field: the
published `scheduler.recovery-plan.v1` carries none and says a payload cannot activate itself, so
no wire field is added. The plan is checked against the published schema, must be
`GENERATOR_OUTPUT` and current, an injected `PlanIntegrityPort` must prove that this exact content matches its
`content_digest`, and a `PlanValidationPort` must return a fact whose origin is
`INDEPENDENT_VALIDATOR`, from a validator that is not the plan's generator, `VALID` with nothing
unverified, and bound to the exact world, plan id, content digest, snapshot revision and
recommended candidate. `INCOMPLETE` (the best verdict of the current validator), `INVALID`, an absent,
unavailable, malformed or mismatched fact, a fixture, expired or unknown-field plan and a bad clock
are never eligible. There is no origin parameter or waiver, so an AI-originated plan, a human edit
and a fallback take the same path. `EligibilityDecision.permits(binding, now=...)` checks that a decision
is eligible, current and for exactly that action's plan; it is not a token, so ask again at each use.
A declared digest proves nothing about the content in front of the gate, and the producer's digest rule is not
published, so **no integrity check ships and, until one is supported, nothing is ever eligible**
(`PLAN_INTEGRITY_UNVERIFIED`). The decision also records its own fingerprint of the content it judged
(distinct from the producer digest) so `decision.covers(plan)` tells a consumer whether the plan it holds is the
one that was judged. A faulty or raising schema, integrity or validation port is a stable NOT_ELIGIBLE reason.
Which provider is trustworthy is a deployment fact: none ships here and no attestation is invented.
It is not wired into `GuardedSubmitter`, which still revalidates every action itself.
