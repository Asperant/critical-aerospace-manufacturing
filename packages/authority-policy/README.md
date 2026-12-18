# CAP Authority Policy — WP-HITL-001 / WP-HITL-006

This package loads a versioned `AuthorityPolicy` artifact and deterministically
classifies a closed set of protected action identifiers. It returns one of the
canonical outcomes: `AUTO_ALLOWED`, `HUMAN_REQUIRED`,
`DUAL_APPROVAL_REQUIRED`, `DENIED`, or `BREAK_GLASS_ONLY`.

The artifact records the canonical L0–L4 model and the default action-level
mapping. Its executable map is limited to the eight action identifiers in the
current protected-action surface. Unknown actions, action versions, policy
versions, variants, worlds, malformed context, stale state, missing preapproval,
or failed Level 2 conditions are denied.

Level 2 requires a catalogued action, bounded scope, deterministic validation,
fresh state, explicit preconditions, acceptable operational impact, a
pre-approved versioned policy, and auditable execution. `EvaluationContext`
contains those trusted facts and deliberately has no AI recommendation, model
confidence, or requested-authority field. Additional fields are rejected.

The caller must assemble the context from trusted Action Catalog metadata and
canonical operational facts. In particular, `trigger_fact_verified` is a
caller-supplied fact; this package does not authenticate its source. The
Automation runtime is the enforcement boundary and is not implemented here.
This package cannot create approvals, authorize identities, mutate Core, or
execute commands.

The policy-only classification for production material scrap requires dual
approval. There is no catalogued scrap action in the current protected-action
surface, so attempting to evaluate `ScrapMaterial` is denied until a canonical
action is added through its owning scope.

The action variants deliberately preserve the canonical defaults: narrow
protective hold may be Level 2 if every gate passes; broad or unclassified hold
is Level 3; predictive machine isolation is Level 3; only a verified realized
machine-failure fact can use the Level 2 isolation path; hold release and
machine return-to-service retain human approval requirements; schedule
activation, production-impacting maintenance commitment, major priority change,
and rework execution require human approval.

`DispatchLot@v1` is an exact versioned ActionCatalog entry. Its default
`UNCLASSIFIED` variant is denied. Only `ROUTINE_ACTIVE_VALIDATED_SCHEDULE` can
be L2 when all deterministic gates pass. The Core permission check remains the
separate exact `core.lot.dispatch` boundary; this package does not authenticate
permission inputs or treat caller-supplied permission strings as credentials.
Trusted Automation context must establish active schedule and revision binding,
fresh lot revision and WorldID, lifecycle/execution/hold state, route operation,
resource eligibility, deterministic policy and idempotency. Missing or
untrusted facts remain denied.

Numeric risk thresholds and RBAC are not introduced here because the canonical
specification defers them. Contextual classification uses the canonical factor
list and only the explicit default categories.
