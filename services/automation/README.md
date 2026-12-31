# Automation: revalidation, ActionCatalog and gate, outcomes, workflow design (WP-AUTO-001, WP-AUTO-003..005)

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
`NOT_VERIFIED` here and is `automation.outcome` (below). Cancelling a caller does not undo
an accepted effect.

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
from a `PolicyContextPort`. `TrustedDispatchPolicyContext` now implements the
DispatchLot join and returns no context unless server-side Core, Scheduler,
independent Validator, Simulator and policy ports provide mutually consistent facts.
It checks the Core active-schedule fact (not a Scheduler self-assertion), exact proposal
and plan bindings, PRIMARY world/run/branch, lot/route/operation revisions, independently
validated schedule provenance, fresh physical state and resource eligibility. The
Core-referenced lot revision is compared with the Simulator snapshot mapping; the
Simulator's local revision remains an independent opaque value. Missing, stale,
contradictory or unavailable facts deny. CHG-101 provides a dedicated read-only
identity, and `policy_context_runtime.build_trusted_dispatch_policy_context` builds
separate authenticated transports that verify the canonical issuer, per-resource
audience, client and exact singleton scope before parsing strict versioned responses.
Each response must echo the complete query binding and exact typed fact shape.

The adapter's production ports must be composed from authenticated reads owned by
their producers: Core provides the current lot and active-schedule revisions,
Scheduler provides the exact proposal/plan and resource assignment, the independent
Validator provides evidence for that same plan and source revision, Simulator
provides current physical availability/eligibility plus an explicit Core lot-revision
reference, and the policy registry provides the exact `DispatchLot@1` rule. The
`ActionBinding` is only a lookup key; it cannot fill in any missing fact. The four
producer APIs and a production `GuardActivities` runtime are not yet deployed or
registered; the composition root is unconfigured in Compose and no live dispatch is
enabled. Missing endpoints, authentication failures or unavailable producers yield no
context.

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

## Workflow design with stub activities (WP-AUTO-001 preparation, DN-AUTO-DESIGN)

`run_protected_action(workflow_id, binding, command, activities=, runtime=, approval_timeout=,
verification=)` sequences one action: validate, request approval, wait, revalidate and submit
once, verify. `GuardActivities` runs the real `ActionGate`, `GuardedSubmitter` and
`verify_attempt` over injected ports; the clock, timers and signals come from a
`WorkflowRuntime`. It is engine-neutral: **no Temporal, worker, stored state or deployment**.

A signal only wakes the workflow; the guard reads the approval back before the send. A wake-up
while the approval is still missing or not yet valid sends nothing and keeps waiting until the
original deadline; an expired, revoked, self or mismatched approval ends the wait. An action that
once needed approval keeps needing it even if policy relaxes. Only a verified canonical effect
gives `COMPLETED`; an unknown one gives `MANUAL_INTERVENTION_REQUIRED` with
`UNKNOWN_VERIFY_REQUIRED`, with no resend and no reversal. Timeout and verification bounds have no
defaults. The result keeps the policy revision the instance was validated under and, beside it,
the revision checked by each submit attempt.

An instance that stops before sending (cancel, timeout, denial, provider failure) reports
`CANCELLED` or `FAILED`, an `end_reason`, `sent=False` and **no action outcome**: another instance
or process may have sent the same action. This design therefore cannot finalise an action-level
cancellation; that needs real engine identity or reconciliation.

Not provided: an approval request or decision-notification contract (IC-AUTO-002), a published
workflow state (IC-AUTO-001), any real adapter, and durability. The guard's ledger is
process-local, so a restarted or second process is protected only by Core idempotency, and an
engine must never automatically retry the submit activity. The tests are design tests, not
TEST-AUTO-WORKFLOW, TEST-AUTO-RESTART-001 or AV-SCEN-06.

## Temporal SDK component (WP-AUTO-001, CHG-035)

`temporal_workflow.ProtectedActionWorkflow` registers `cap.automation.protected-action.v1`.
It runs the design sequence on Temporal timers, signals and activities. Each activity has one
attempt and an explicit timeout; a possibly sent command is reconciled, never resent. The
`decision_recorded` signal only wakes the workflow. The guard reads the actual approval again.
Engine cancellation before a possible send stops this instance without an action outcome;
after a possible send it preserves effect verification. Termination proves no business outcome.
A duration whose deadline exceeds the calendar fails the workflow before activities. The start
argument is taken as an undecoded payload and decoded inside the workflow: a payload that cannot
be decoded, has a boolean for a duration or a verification delay, or a `max_attempts` that is not
an integer, ends it as a non-retryable `MalformedInput` with no
activity, instead of a workflow task that fails for ever. A failed start still occupies the
action's workflow id. Not covered: a start with two or more arguments still stalls, signal and
activity arguments are decoded by the SDK. Submit admission uses the injected trusted UTC activity clock, not workflow,
server or simulation timestamps.

`workflow_context.WorkflowContext` carries exact world, correlation, causation, trace and
UTC-or-simulation metadata as replayable input. `activity_context.restored` adds engine workflow,
run, activity and configured worker identity, exposes it within the activity, and clears it
on exit. The worker identity is the same value registered with the SDK, not a claimed caller
identity. It preserves
causal hops separately and adds no identity, authorization or transport header. The workflow
import graph loads no guard, policy loader or contract registry; existing package exports remain.

`worker.build_worker` requires bound activities and a trusted clock. Its explicit component
profile uses `max_cached_workflows=0`: full process SIGKILL tests use this same history-replay
profile. SDK test-server 1.42.0 stalled on a dead sticky queue with default and 2-second sticky
profiles; cached failover is not validated. No throughput claim is made. `python -m automation.worker`
refuses to connect or start because real adapters and authenticated signalling are still missing.
The internal lifecycle query is not published IC-AUTO-001; approval creation/notification and
IC-AUTO-002 remain unavailable. A lost worker's process-local ledger is not durable idempotency;
WP-AUTO-002 and real Core reconciliation remain required.

`ProtectedActionInput.verify_attempts` (WP-AUTO-002, default 1) lets the engine retry only the
read-only VERIFY activity when the activity itself fails or times out, for example after its
worker is killed. An unavailable or missing effect is not an activity failure:
`VerificationPolicy` governs it, and each of its attempts may use up to `verify_attempts`.
Context and malformed-request errors are not retried; backoff is the SDK default. Validate,
approval and submit keep one attempt, and no retry ever sends. A bad count is refused before the
start call; from another client it fails the workflow before any activity. Exhausted attempts end
UNKNOWN with manual intervention. No recovery time is promised: it depends on the caller's
timeouts and needs runtime measurement. Core lookup, a pre-send effect check and an effect ledger
do not exist.

**Concurrency and timing (WP-AUTO-007).** When an instance that ran the action sequence ends,
the workflow logs one `automation_timing` record on the `temporalio.workflow` logger:
`end_state`, `observed_seconds` from the first to the last lifecycle change, `approval_wait_seconds`,
`approval_wait_intervals` and `other_seconds`. It reads the workflow's clock, not the engine's
start time, adds no command or history event and is silent on replay; a re-executed workflow task can log it again. If that clock
steps back, `timing_valid` is false and the three durations are omitted. An error while observing or
logging drops the record without touching the action; a log handler that blocks is not isolated. A wait
includes any time no worker was available, so it is not human think time. `other_seconds`
includes verification delays and is not the control-plane overhead of NFR-PERF-011/013, which
needs the authorization-ready step, the canonical effect, inspection evidence and the declared
exclusions. An instance refused at admission or terminated by the engine logs nothing. The
concurrency test holds 50 actions waiting on one worker with doubles, replaces the worker and
checks each action's state, context and single send; it is not an NFR-CAP-008 result.

SDK tests use the pinned official test-server binary with activity/Core doubles. Both archive
and binary hashes are checked before execution; a bad/missing download fails. Replay and
uncached worker restart tests are component evidence, not shared-server 1.32.1 compatibility,
DEP-095, full TEST-AUTO-RESTART-001, AV-SCEN-06 or E2E acceptance. They run as component tests
within the existing Automation CI step; parser/clock/download-verifier tests remain unit tests.
No shared service, deployment or protected business action was started. The original design
tests above remain in-process tests; this SDK adapter does not turn them into formal evidence.

## Workflow state read (WP-AUTO-001, IC-AUTO-001 `automation.workflow-state.v1`)

`workflow_state.read_workflow_state(client, environment_id=..., world_id=..., action_id=...,
clock=..., timeout=...)` reads the latest engine run of one action and keeps every read on that
run: `describe` for the engine status, the `cap.automation.state.v1` query for what the run knows
about itself and, only for a completed run, its typed result for the end reason and outcome.
`timeout` bounds each engine call. `None` means no run is retained now, not that none ever ran.

`observation` says what the record is worth. `CURRENT` is a sample taken while the run was running,
not a freshness or authority guarantee. `TERMINAL` comes from the actual result. `LAST_OBSERVED` is
the last state of a run that closed without a readable result. `UNAVAILABLE` has no state: the run
never entered the action sequence, or no worker with the query answered. Identity fields are filled
only from the admitted input the run reports, never from the caller's arguments; `branch_id` is
always null because the workflow holds none. A mismatched or self-contradicting answer raises
`WorkflowStateError`. The lifecycle is the newest 64 entries, not an audit history. No HTTP route,
caller authorization or UI consumer exists.

## Workflow history API and worker (WP-AUTO-006, FR-AUTO-011)

`automation.history_worker` polls Temporal and writes the workflow-history projection;
`automation.history_api` serves it to `cap-operations-bff` and `cap-ai-intelligence`
(scope `automation:workflow-history:read`). Both are Compose services
(`automation-history-worker`, `automation-history-api`). The projection is an audit view:
it grants no approval, sends no command and changes no Core state.

- **Environment.** `infra/compose/stack.sh` writes `automation-history-api.env` and
  `automation-history-worker.env` under `CAP_PLATFORM_STATE_DIR`; do not commit or copy them.
  The API connects as `cap_automation_history_reader`, which reads the projection only. The
  worker writes the projection as `cap_automation_runtime` (`CAP_AUTOMATION_HISTORY_DSN`) and
  looks up approvals as `cap_automation_approval_audit_reader` (`CAP_APPROVAL_AUDIT_DSN`), a
  role no other service uses. Compose sets the telemetry identity;
  `OTEL_EXPORTER_OTLP_ENDPOINT` is optional.
- **Audit binding (CHG-154).** `demo-migrate` creates the worker's audit reader role.
  `hitl-migrate`, which owns the `audit` schema, then applies the approval-audit migrations and
  grants that role `USAGE` on `audit` and `SELECT` on `approval_records`, `approval_consumptions` and
  `approval_requests`, nothing else there; the worker waits for it. `approval_link` stays empty
  until a matching approval record exists. `hitl-approval` writes those records, but linkage has
  not been demonstrated in Compose.
- **Health.** `GET /healthz` on port 8086 returns 503 when the projection store is
  unavailable. The worker's container check only proves that the process is alive, not that a
  sync succeeded.
- **Logs.** `cap.log/v1` JSON lines on stdout, service `automation-service`.
  Successful health probes are not logged. An idle poll is logged once at start, then stays
  below `INFO`.

| Event | Meaning and next check |
|---|---|
| `automation.history_request_completed` | Route, status and duration; `correlation_id` is the caller's `X-Correlation-Id` or a new one |
| `automation.history_request_failed` | 401/403: caller identity or scope. 503: signing keys or store. 500: see `error_type` |
| `automation.history_api_unavailable` | Rejected configuration; the message names the setting |
| `automation.history_run_synced` | A run was inserted or updated, with its correlation and workflow ids |
| `automation.history_run_failed` | The named run could not be projected; the cycle stops there |
| `automation.history_sync_completed` | Counts for one poll |
| `automation.history_sync_failed` | The worker exits 2 and Compose restarts it; check Temporal, PostgreSQL and `error_type` |

Error events carry the exception type, not its text. Persistence through a real Temporal
worker restart (DEP-095, owned by Yavuz) is not evidenced yet.

## Outcomes and effect verification (WP-AUTO-005)

`automation.outcome` is read-only and never sends. `classify(request, submission.outcome)`
gives an `AutomationOutcome`: Core `ACCEPTED` is the non-terminal `ACCEPTED` (never success),
`REJECTED` is final, an idempotency `CONFLICT` is `FAILED_KNOWN`, and `UNRESOLVED` or no answer
(a lost ACK) is `UNKNOWN_VERIFY_REQUIRED`. `verify_effect(prior, request, EffectPorts(core, twin),
VerificationPolicy(attempts, delays), sleep)` then advances `ACCEPTED` or
`UNKNOWN_VERIFY_REQUIRED`: `VERIFIED_SUCCESS` needs a Core event bound to this command (type
`production.lot-held` v1/v2, same world, `causation_id` equal to `command_id`, same lot, hold id and
reason) **and** a Twin `VERIFIED` for that same event. Everything else stays
`UNKNOWN_VERIFY_REQUIRED` with a reason: no event yet, a port that fails or answers malformed
data, an event that is not this command's, Twin `PENDING`, `MISMATCH`, `SUPERSEDED` or
`UNSUPPORTED`. Silence is never a failure and never a reason to re-send. Retries only re-read,
are bounded (at most 10 attempts, delays 0..300 s) and use an injected `sleep`; a durable workflow
should call `verify_attempt` from a timer-driven activity instead. A final outcome is returned
unchanged: re-running `verify_effect` on `VERIFIED_SUCCESS`, `REJECTED` or `FAILED_KNOWN` touches no
port, and an outcome of another request raises `OutcomeBindingError`.

Only `PlaceLotOnHold` has a published Core event Automation may rely on (`core.lot-held`,
declared consumer "Automation verification"). `DispatchLot`, `ReleaseMaterialHold` and
`CreateMaintenanceWorkOrder` have none, so they end `UNKNOWN_VERIFY_REQUIRED /
EFFECT_CONTRACT_UNAVAILABLE` without reading a port.

Not done and not claimed: contract readiness (see below); a real Core effect lookup (DN-CORE-CMDEXEC) and Twin verification adapter (DEP-103,
DN-TWIN-VERIFY); the durable workflow step (DEP-102, DN-AUTO-EXEC); `CANCELED_BEFORE_EFFECT`
is a valid state but nothing here produces it (orchestration, WP-AUTO-001); manual
reconciliation runbook; AV-SCEN-01, RES-DUP-001, RES-WORKER-001, BENCH-E2E-001. The ARCH-INV-052
vocabulary is used; WBS prose says `FAILED`, which this reads as `FAILED_KNOWN`. Tests use test
doubles and are development evidence only.

### Published contract: IC-AUTO-004 `automation.outcome.v1`

`contracts/v1/automation-outcome.v1.schema.json` with three example fixtures, registered in
`packages/contracts/registry/automation.outcome.v1.json` (ARTIFACT, producer
`automation-service`, owner Batuhan Kaya, declared consumer Command Center; the producer is
added to `producer-authorities.json` with source root `services/automation/contracts/`).
`AutomationOutcome.record()` is the payload. docs/02 fixes only the name and ownership and says
exact schemas are produced during implementation, so this first version needs no change request;
the fields are the identity the model already carries (the Core command identity and Automation's
`action_id`), the ARCH-INV-052 states, open Automation-owned reason codes, Core's answer, the Core
event id and the Twin status as received. The schema enforces the model's invariants (a verified
effect needs a Core event, Twin `VERIFIED` and no reason; `ACCEPTED` is non-terminal and never a
verified effect) and a test checks that it accepts exactly what the model can build. Registering it
is not a CONTRACT_READY declaration, no consumer is bound, and a fixture is an example, not evidence
of an executed effect. Not defined: the Twin's own status vocabulary (Twin-owned, kept as received),
any field the Command Center might want beyond this record, and a durable outcome history.

The supported effect check compares the Core `production.lot-held` event with the command's lot,
hold id and hold reason (Core copies `hold_reason` into the event `reason`), the world and
`causation_id == command_id`. It does not claim full payload equivalence: the new lot revision and
aggregate version are not predictable from the command and are not compared.
