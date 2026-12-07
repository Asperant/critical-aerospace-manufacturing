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

This is a component contract and storage adapter. The repository has no
integrated approval service or complete producer/command/effect verifier wiring
on the current main revision. Authentication, authorization, policy evaluation,
protected-action catalog coverage, service migration registration, and the
AV-SCEN-01 / TEST-SEC-AUDIT real-runtime checks remain integration obligations.
The migration is not applied to a shared database here, and this component does
not claim 100% system-wide protected-action coverage.
The owning deployment must grant the designated service role only the required
read/insert permissions; the service role name and migration runner are not
defined by this component.

The adapter expects a psycopg AsyncConnection-compatible connection supplied by the owning
application; transaction lifecycle and connection-pool ownership stay with
that application. No new service, database, or telemetry dependency is added.
