# Approval request binding semantics — WP-HITL-002 / WP-HITL-006

This package defines an immutable binding value for the exact proposal, optional
recovery plan and schedule candidate, target, world, base operational revision,
material decision context, risk classification and approval authority required
when an `ApprovalRequest` is created. It implements semantic comparison only.
It does not persist requests, authenticate actors, evaluate policy, approve
actions, mutate Core, or execute Automation commands. Callers must provide
context from trusted service state; proposal prose and model output are not
authority inputs.

The binding includes:

- `action_proposal_id` and exact `proposal_revision`
- `recovery_plan_id` and immutable `recovery_plan_content_digest` when a plan is involved
- `schedule_candidate_id` when a schedule candidate is involved
- exact `target`, `world_id` and `base_revision`
- `decision_context_version`, which must change whenever target, affected
  material, selected plan, relevant schedule, action scope, operational impact,
  evidence context or policy context changes
- the risk class, policy identity/version, action/version/variant, authority
  level, decision, reason code, hard-human and dual-approval flags, required
  approver roles and required approval count

IDs and revision tokens remain opaque and are compared without normalization.
The producer supplies `decision_context_version`; this package does not invent a
hash or serialization format for material context. A missing recovery plan is
explicit: both plan fields are null. The plan content digest binds exact plan
content and is not a signature or validator certificate. Expiry and replay
handling belong to WP-HITL-003.

Any changed proposal, plan, target, world, base revision, decision-context
version, risk class or authority outcome returns `SUPERSEDED`. The caller must
persist that lifecycle transition and create a replacement request; this pure
package changes no stored state. Dual approval requires at least two approval
slots with exact cross-role requirements. The pure quorum evaluator checks
persisted approval views against the exact request ID and binding digest, rejects
self-approval, non-human actors, unauthorized roles and repeated principal IDs,
and reports `PENDING`, `APPROVED` or `INVALID`. The caller must supply records
from a trusted durable store and authenticated identity context. The evaluator
does not persist approvals, authenticate actors, check expiry, or authorize
execution; those remain runtime obligations.

`ApprovalRequestBinding.to_mapping()` returns the binding slice for embedding in
`IC-AUTO-002 ApprovalRequest`. The full `ApprovalRequest` schema is still an
implementation-time finalization owned by its canonical producer. The
Automation service remains the runtime persistence and enforcement boundary;
integrating this binding into durable requests and proving AV-SCEN acceptance
are downstream obligations.
