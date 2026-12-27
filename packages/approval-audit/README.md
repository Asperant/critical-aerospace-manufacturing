# Approval audit record component

This package implements the WP-HITL-005 record boundary for FR-HITL-008 and
NFR-SEC-010. It captures decision, subject, exact revision-binding content,
actor and authority metadata, policy result, world/environment, and references
from proposal through plan, command, observed effect and effect verification.
Each approval decision is a separate immutable row so distinct approvers remain
individually attributable.

PostgresApprovalRecordStore targets PostgreSQL's canonical audit schema. The
migration makes rows append-only for ordinary database roles. Identical record
retries are idempotent; reuse of a record ID with different content fails.
Database errors propagate so the protected-action caller can fail closed. An
append result is within the caller's transaction; the protected effect must wait
until that transaction commits. The store does not replace observability logs
and stores no secret credentials.

This is a component contract and storage adapter. CHG-107 defines versioned
approval-request, human-decision, and trusted Core verification v2 schemas in
`contracts/`; they are registered centrally. The repository still has no
integrated approval application service or complete producer/command/effect
verifier wiring on this revision. Authentication, authorization, policy
evaluation, protected-action catalog coverage, service migration registration,
and the AV-SCEN-01 / TEST-SEC-AUDIT real-runtime checks remain implementation
and integration obligations.
The migration is not applied to a shared database here, and this component does
not claim 100% system-wide protected-action coverage.
The owning deployment must grant the designated service role only the required
read/insert permissions; the service role name and migration runner are not
defined by this component.

The adapter expects a psycopg AsyncConnection-compatible connection supplied by the owning
application; transaction lifecycle and connection-pool ownership stay with
that application. No new service, database, or telemetry dependency is added.

## Trusted execution approval lookup

`PostgresApprovalVerifier.verify` is the HITL-owned, read-only lookup contract for
`ExecuteApprovedReworkDirective.v1`. Callers provide `approval_request_id`, the
exact immutable binding, and a service identity already authenticated by the
trusted transport. The binding includes action type, directive/proposal IDs and
revisions, lot/component target scope, expected Core revision, WorldID, policy
version, expiry, command idempotency key, approved route visit and operation,
and the authenticated requester identity. It also carries the existing
`ApprovalRequestBinding`, including its exact recovery plan and decision
context, policy authority, permitted approver roles, and required approval
count. The canonical `base_revision` field must equal `expected_revision`.
The lookup requires matching approved human records that satisfy the policy's
distinct-person quorum, matching policy version, non-self-approval, current
expiry, and a not-yet-executed audit outcome. Missing, stale, mismatched,
denied, or incomplete-quorum decisions fail closed.

Verification is read-only. `consume` re-verifies and records one consumption
per approval request in the HITL database. A retry with the same binding,
authenticated consumer, and idempotency key returns the same receipt, including
after expiry; a different consumer or key conflicts. The receipt proves only
that HITL recorded consumption. It does not prove that a Core command was
accepted, committed, or had its effect verified. Core must revalidate the
current target revision and approved route visit/operation, then owns durable
command idempotency and execution. Core must reject a first execution after the
receipt's expiry; a retry after expiry may only return an already-persisted
Core outcome under the same idempotency key. No distributed transaction or
cross-service atomicity is implied. The owning service must commit the database
transaction before it transmits the consumption receipt to its caller.

## CHG-107 application contracts

The create contract does not accept requester or approver identity fields. The
application service must derive the Automation requester from verified service
authentication plus verified actor delegation, and derive a human decision
actor from a verified human principal plus the BFF's authenticated delegation.
The response binds exact action, proposal, target revision, world, run, branch,
policy, quorum, expiry and idempotency. These schemas do not turn an approval
into command execution.

Files named `*.synthetic.json` are registry schema fixtures only. They represent
no actual request, human decision, verification, or acceptance evidence.
# Authenticated Approval Center listing and revision semantics

`GET /internal/v1/approval-requests` uses `approval-requests-query.v1` and
returns `approval-requests-page.v1`. The BFF service token must carry
`hitl:approval:read`; a verified `X-Cap-Actor-Context` must bind the same
world, run, branch and correlation ID as the query. HITL filters requester or
required-approver-role visibility in PostgreSQL before keyset pagination.
Each page reauthenticates and rechecks visibility. The current canonical
approval and actor contracts have no tenant claim or tenant binding; no tenant
boundary is inferred from a browser field.

Revision and digest fields have separate meanings:

- `binding.expected_revision` is the protected action's expected canonical
  target/Core state revision.
- `request_revision` is the immutable approval-request snapshot revision
  (currently `1`).
- `binding_sha256` is the SHA-256 digest of the canonical immutable approval
  binding.
- The new `approval-decision-command.v1` carries a required `policy_version` and
  HITL checks it against both bound policy-version fields. The existing
  `approval-decision-submit.v1` input remains unchanged for compatibility.

This contract work traces to FR-HITL-001, FR-HITL-002, FR-HITL-003,
FR-HITL-006, FR-HITL-008, FR-UI-006, FR-SEC-001 and FR-SEC-002. It provides
authenticated listing and exact decision binding; browser and live-service
acceptance remain separate evidence.

The listing summary omits request/decision idempotency keys and presentation
evidence. Detail is separately authorized, and decision, verification,
consumption and durable command execution remain distinct operations.

## Break-glass (WP-HITL-007)

`cap_approval_audit.break_glass` and migration `0004_break_glass.sql` implement
the Level 4 exceptional path for FR-HITL-010 / NFR-SEC-012:

- A `BreakGlassGrant` is human-only at L4, needs an explicit `BREAK_GLASS_ONLY`
  policy result (`DENIED` never implies eligibility), carries actor, reason,
  incident, action, target, world/environment scope and a bounded window, and may
  override only `APPROVAL_QUORUM`, `SOFT_GOVERNANCE_GATE` or `TIMING_CONSTRAINT`.
  Hard limits (identity, audit, typed command schema, world isolation, target
  existence, Core domain invariants, data integrity, Oracle isolation) and the
  `DIRECT_DATABASE_MUTATION` / `AI_BREAK_GLASS` classes are refused, in code and
  by table constraints. The deployment must pass `max_duration`; there is no
  default ceiling.
- `PostgresBreakGlassStore.authorize_use` checks actor, action, target, world
  and window against the stored grant and appends the `BREAK_GLASS_USED`
  (severity `HIGH`) record in the caller's transaction before returning; the
  database rejects a use row that does not match its grant or window. It also
  emits a WARNING log line as the alert; the audit row is authoritative. The
  authorized use still needs its typed command to pass Core validation.
- Every use stays in `pending_reviews()` until a human `BreakGlassReview`
  (why needed, why the normal path failed, what was applied, impact, corrective
  action) is appended. All three tables are append-only.

No caller in a service uses break-glass yet: the automation gate still denies
`BREAK_GLASS_ONLY` actions (`BREAK_GLASS_NOT_AUTOMATABLE`), so the path is not
enabled in any deployment on this revision.
