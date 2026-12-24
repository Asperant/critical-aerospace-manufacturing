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

## Owner actions requested

### Asrın / Core

1. Confirm whether Core has a canonical persisted association from the opaque
   `incident_id` to an order, lot and/or serialized component. Identify the
   owning record/table or event and its exact revision semantics.
2. If present, publish the owner-approved read contract and producer route. Its
   request/result must bind `incident_id`, `world_id`, `simulation_run_id`,
   `branch_id` and `base_revision`, and return source record identities and
   revisions. Missing, ambiguous, stale and mismatched associations must be
   distinct unavailable/conflict outcomes; none may be treated as negative
   evidence.
3. If no canonical association exists, record that fact and the Core-owned
   producer write path that will create it. Do not infer an association by
   scanning arbitrary event history or matching incident text.

Once the source and governance decision are recorded, Asrın will implement the
AI authenticated read adapter and bind it in the application factory.

### Batu / Simulator and Asrın / Core-Twin

1. Batu and the Core/Twin owners designate one canonical source for each
   supported world kind. Simulator-created `WHAT_IF`, `REPLAY` and
   `COUNTERFACTUAL` worlds must resolve from the Simulator-owned world record;
   Core or Twin may answer only for kinds they canonically own.
2. The producer owner publishes the read contract, exact route, source revision,
   and unavailable/mismatch semantics. It must bind
   `(world_id, simulation_run_id, branch_id)`; branch-name inference and signed
   ActorContext roles are not sources of world kind.
3. If no producer exposes this fact, confirm the gap and the owning producer WP
   so the new contract can proceed through this CHG before Asrın writes the AI
   client adapter.

Candidate contract names in CHG-157 are placeholders for owner review, not
registered identities.

### Yavuz / Platform

After governance and producer contracts are approved, identify the deployment
revision and provide the exact service identities, audiences, scopes, endpoints,
database/RAG settings, provider/model identity and protected secret reference
names needed by the AI factory. Do not send secret values. Deployment follows
Yavuz's platform-owned path; this handoff requests no shared-stack restart or
credential operation.

### Asrın / AI and RAG

Return an exact deployment binding or an explicit `NO_READY_BINDING` for each
of the following before the RCA route is enabled:

1. `CorpusVersion` ID and digest, current rights-review identities/statuses,
   and the exact `RetrievalProfile` ID/version bound to that corpus. Confirm the
   corresponding Qdrant collection/index and sparse/dense encoder identities.
   Do not choose a candidate document, collection, profile, or fallback from a
   client request or a mutable alias.
2. Provider `ProviderIdentity` (provider ID, mode, model ID and immutable
   revision where available), the accepted `AIBehaviorBundle` version, egress
   policy, budget profile and cost-accounting binding. The deployment must
   provide endpoint and protected secret-reference names only; no source or
   image may supply defaults.
3. The exact authenticated read scopes/audiences and service endpoints after
   the Core/world producer contracts are approved. Map each route to the
   minimum producer scope; the RCA tool allowlist remains server-owned.

If any item is unavailable, keep `POST /v2/agent-runs` unregistered and return
the precise missing binding to the owner rather than substituting deterministic
or in-process test components for production.

## Existing Operations BFF handoff

CHG-156 remains the consumer contract: `POST /v2/agent-runs` with
`ai.rca-invocation.v2`, service client `cap-operations-bff`, audience
`ai-intelligence-service`, and exact scope `ai:agent-run:create`. The signed
ActorContext binds the same world, run, branch and correlation values as the
request. Keep the BFF request unchanged: it carries only incident ID, base
revision and retrieval intent in its input context. The BFF must not send
world kind, operational target IDs, evidence, citations, policy or profile
selection.

Yavuz's BFF owner action is to confirm the current v2 consumer mapping still
uses the above route, audience and exact create scope, forwards the same signed
ActorContext/request world, run, branch and correlation, and does not add
world-kind or operational targets. Keep the consumer disabled until Asrın's
factory has trusted producer adapters, an exact rights-approved corpus/profile,
an accepted provider/model behavior binding, and authenticated service
composition. Component checks do not satisfy live RCA acceptance.

## Completion order and returned artifacts

1. Core and Simulator/Twin owners return the authoritative source, owner WP,
   record revision semantics and proposed/registered contract IDs.
2. Governance records the approved contract scope and required consumer review.
3. Yavuz returns deployment revision, exact non-secret identity/scope/audience
   names, endpoint/config bindings and secret-reference names.
4. Asrın records the exact rights-approved RAG/provider bindings or
   `NO_READY_BINDING`, then implements the authenticated Core/world adapters
   and app-factory composition once producer scopes exist. Supply negative
   exact-binding tests and a live producer-backed integration run.
5. Yavuz confirms the unchanged BFF v2 mapping and enables it only after the
   production prerequisites above pass. No component-only result is full
   RCA/RAG acceptance.
