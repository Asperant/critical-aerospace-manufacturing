# Approval request binding semantics — WP-HITL-002

This package defines the immutable binding fields carried by an `ApprovalRequest`
for the exact proposal, optional recovery plan and schedule candidate, WorldID and
operational revision that the human is asked to approve. It implements semantic
comparison only. It does not persist requests, authenticate actors, apply policy,
approve actions, mutate Core, or execute Automation commands. Callers must supply
current context from trusted service state; AI text is not an authority source.

The binding fields are:

- `action_proposal_id` and `proposal_revision` from the proposal
- `recovery_plan_id` and `recovery_plan_content_digest` when a plan is involved
- `schedule_candidate_id` when a schedule candidate is involved
- `world_id`
- `base_revision` for the operational state on which the request was based

IDs and revision tokens remain opaque and are compared exactly. The plan's
`content_digest` is used as its immutable content-revision token; the canonical
RecoveryPlan contract says it binds exact plan content and is not a signature or
validator certificate. A missing plan is explicit: both plan fields are null.
The operational freshness check is revision equality. Time-to-live and expiry
remain with WP-HITL-003.

A material target, affected-material, selected-plan, schedule, action-scope or
impact change requires a changed proposal revision and, when plan content changes,
a changed plan content digest. The replacement `ApprovalRequest` must bind those
new source identities and the current world/base revision. Comparing changed
proposal/plan/candidate identities, WorldID or base revision returns
`SUPERSEDED`; the existing request cannot be reused. Mismatch results contain
field names only, not bound values. The caller performs persistence and the
request lifecycle transition.

`ApprovalRequestBinding.to_mapping()` produces these fields for embedding in the
future `IC-AUTO-002 ApprovalRequest`. The Master Project Specification leaves the
full `ApprovalRequest` schema for implementation-time finalization; this package
therefore defines only the WP-HITL-002 binding slice. The Automation service remains
the runtime persistence and enforcement boundary. Mapping the Scheduler's
`content_digest` to the final ApprovalRequest wire field is an integration
obligation for DEP-092; no Automation runtime or end-to-end acceptance is claimed.
