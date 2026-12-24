# CHG-157 — Trusted RCA context producer handoff

**Status: DRAFT.** This handoff records the missing contract surfaces found in
the current canonical Core/Twin sources. It does not authorize a contract or
deployment until the source owners confirm the authoritative producers.

## Evidence from current contracts

- `core.order-query.v1` reads one order by `order_id` and explicitly has no
  world or counterfactual binding.
- `core.event-history.v1` binds world, simulation run and branch, but its
  declared consumer and purpose are Twin rebuild/replay. It returns retained
  event envelopes; it does not define an RCA incident-to-order association.
- `core.facility-state-query.v1` provides a world-scoped snapshot with run and
  branch selectors, but its contract has no `world_kind` or incident mapping.
- `core.lot-operational-semantics.v1` includes `related_incident_id` in its
  transport-free rework semantics and explicitly does not define world binding.
- Twin scheduling snapshots bind world and snapshot revision/freshness. Twin is
  a projection, and the contract does not identify a canonical world kind or
  RCA incident mapping.
- `security.actor-context.v1` verifies world, run, branch and correlation, but
  does not carry world kind. Those signed claims cannot establish a world kind.

These sources cannot resolve the existing `ai.rca-invocation.v2` request into
trusted operational records by themselves. In particular, the RCA service must
not guess an order from an incident string or accept an order/lot/world-kind
field supplied by the BFF.

## Producer decisions requested

### Asrın / Core

Confirm the Core-owned source and lookup semantics for mapping an opaque
`incident_id` to canonical order, lot and/or serialized-component identities.
The proposed read result must bind the exact incident, world, run, branch and
`base_revision`, and include source record identities/revisions. Missing,
ambiguous, stale, or mismatched associations must be explicit unavailable or
conflict outcomes, never an empty result treated as negative evidence.

If no canonical incident association currently exists, define the Core-owned
producer record and versioned query under the applicable WP and CHG before
implementing the consumer adapter.

### Batu / Simulator and Asrın / Core-Twin

Identify the authoritative owner/source for world-kind resolution. The resolver
must bind `(world_id, simulation_run_id, branch_id)` and return the canonical
kind plus source revision. Simulator-created `WHAT_IF`, `REPLAY` and
`COUNTERFACTUAL` worlds must be resolved by their authoritative source; Core or
Twin may answer only for kinds they canonically own. If no existing producer
exposes this fact, publish a new versioned read contract rather than adding
`world_kind` to the BFF request or ActorContext assertion without governance.

Candidate contract names in CHG-157 are placeholders for owner review, not
registered identities.

### Yavuz / Platform

After the producer contracts and exact scopes are approved, deploy the AI and
producer images through the platform-owned path and deliver only the exact
service identities, audiences, scopes, endpoints, database/RAG settings,
provider endpoint/identity and protected secret references. No shared stack
restart or credential operation is requested by this draft.

## Existing Operations BFF handoff

CHG-156 remains the consumer contract: `POST /v2/agent-runs` with
`ai.rca-invocation.v2`, service client `cap-operations-bff`, audience
`ai-intelligence-service`, and exact scope `ai:agent-run:create`. The signed
ActorContext binds the same world, run, branch and correlation values as the
request. Keep the BFF request unchanged: it carries only incident ID, base
revision and retrieval intent in its input context. The BFF must not send
world kind, operational target IDs, evidence, citations, policy or profile
selection.

The BFF consumer remains disabled until Asrın's server-side factory has the
trusted producer adapters, approved RAG profile, accepted provider binding and
authenticated service composition. HTTP/component checks do not satisfy live
RCA acceptance.
