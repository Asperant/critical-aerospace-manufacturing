# CHG-157 — Trusted RCA context producer handoff

**Status: APPROVED_WITH_CONDITIONS (Core scope).** The project lead approved the
Core C3 technical scope on 2026-12-24. WP-CORE-001's append-only source and
authenticated idempotent write command are implemented in commit
`0f7d2d197d947e185b7dcaf34da2946696b8fab8`. WP-CORE-004's exact-context v1
read adapter and registered contract are implemented in the current worktree.
The work remains unmerged and does not authorize live service activation. The
upstream producer grant, Simulator world-kind source, approved provider/bundle,
and Yavuz-owned deployment bindings remain separate gates.

## Evidence from current contracts

- `core.order-query.v1` reads one order by `order_id` and explicitly has no
  world or counterfactual binding.
- `core.event-history.v1` binds world, simulation run and branch, but its
  declared consumer and purpose are Twin rebuild/replay. It returns retained
  event envelopes; it does not define an RCA incident-to-order association.
- `core.facility-state-query.v1` provides a world-scoped snapshot with run and
  branch selectors, but its contract has no `world_kind` or incident mapping.
- `core.lot-operational-semantics.v1` includes an optional
  `related_incident_id` on a rework directive. The persisted column is nullable
  text with a nonblank check, not an incident foreign key. The directive has no
  world, simulation-run, branch or base-revision binding, and Core has no
  incident or quality-excursion aggregate, producer write path or query in the
  inspected contracts/schema. This is a partial pointer, not an authoritative
  general incident-to-operational-record association.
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

The targeted inspection found no authoritative persisted general association.
The optional rework pointer above is the only pre-existing Core `incident_id`
occurrence; it does not provide the required source or context guarantees. The
project lead has approved the smallest safe Core source/write/read design below
under CHG-157. WP-CORE-001 implementation is underway:

1. Core owner designates the canonical incident/quality-event source and its
   owning WP. If Core has no such source, creating one is a separately scoped
   Core requirement; the AI service, BFF and arbitrary rework writes cannot
   become its producer.
2. Add one Core-owned association write at that source's creation/update
   boundary. Derive typed order/lot/component references from the exact Core
   source and canonical genealogy in the same transaction, or record an
   append-only idempotent association command bound to the source ID and exact
   source revision. Bind the association to `incident_id`, `world_id`,
   `simulation_run_id`, `branch_id` and `base_revision`; preserve immutable
   component identity and reject stale revisions, conflicting replays and
   context mismatch. Never accept client-selected target IDs as authority.
3. Publish one versioned internal read contract keyed by the exact tuple
   `(incident_id, world_id, simulation_run_id, branch_id, base_revision)`. It
   returns typed operational record IDs plus source and association revisions.
   Return explicit `FOUND`, `NOT_FOUND`, `AMBIGUOUS`, `STALE` and
   `CONTEXT_MISMATCH` outcomes. It performs no incident-text matching and no
   event-history scan.
4. The project lead has approved the Core source/WP and C3 scope. Core source
   and write-contract implementation may proceed. Live producer identity/grant
   and integrated consumer work remain gated on the registered upstream source
   and Yavuz-owned identity provisioning.

### Approved Core scope for CHG-157

The approved source owner is **WP-CORE-001** (canonical Core model/schema); the
genealogy-aware query owner is **WP-CORE-004**. WP-CORE-003's generic command
acceptance work is reused for command/idempotency mechanics and is not the
domain source owner.

| Surface | Proposed contract/data | Required semantics |
| --- | --- | --- |
| Canonical record | Core `QualityExcursion`, primary key `incident_id`; append-only source identity, producer event ID, producer/source revision, world ID, simulation run ID, branch ID, Core base revision, and typed linked order/lot/serialized-component IDs | One confirmed quality-decision source per accepted incident identity. Core stores the accepted fact and association; it does not detect excursions or promote perception observations into confirmed quality decisions. |
| Producer write | Registered `core.quality-excursion.v1` authenticated idempotent command; WP-CORE-001 implementation is in PR #704 | Caller is the registered quality-decision producer. Core verifies producer permission, exact world/run/branch, source revision and associated component revisions. Core derives lot/order targets from canonical Core genealogy and checks component target assertions. Persist source plus association atomically. Same producer event and same digest is idempotent; same identity with different content is conflict. Live audience/scope and upstream source binding remain gated. |
| RCA read | Registered `core.rca-operational-context.v1`, owned by WP-CORE-004; implementation is in PR #706 | Exact key `(incident_id, world_id, simulation_run_id, branch_id, base_revision)`. Return typed linked IDs, source identity/revision and association revision. Return exactly `FOUND`, `NOT_FOUND`, `AMBIGUOUS`, `STALE` or `CONTEXT_MISMATCH`; no free-text match and no event-history scan. |

Reject the write on an unknown source identity, stale base/source revision,
world/run/branch mismatch, unresolved or ambiguous genealogy, invalid Core
target, or conflicting idempotency replay. The query is read-only and makes no
new manufacturing state transition. Existing
`lot-operational-semantics.v1.related_incident_id` remains unchanged and is not
the new source. The C3 proposal is approved with conditions. Core may implement
the schema, producer command and versioned contract now; live invocation waits
for the authenticated upstream producer identity/scope and source event
binding. The AI adapter waits for the versioned Core query and exact producer
contracts.

The change is classified **C3 / CR-3** because adding a persisted canonical
quality-excursion source and producer boundary changes Core's domain/schema and
authority surface, even though the read response is additive. Affected WPs are
WP-CORE-001, WP-CORE-004 and WP-AI-003; WP-SIM-004 remains a separate producer
handoff for world kind. Existing AI v2 and BFF v2 requests remain unchanged.

Governance record: CHG-157 is APPROVED_WITH_CONDITIONS as C3. The Core source
owner, WPs and exact source/revision semantics are recorded. Register the
versioned contracts and consumer, update WP-AI-003/DEP-069 and the owning Core
WP trace, and implement exact-binding, idempotency, stale/conflict and
authorization negative tests. CHG-018's zero human PR approval rule is
separate from the project-lead CHG decision.
Do not infer an association by scanning arbitrary event history or matching
incident text.

After WP-CORE-004 publishes its query contract and Yavuz provides the least-
privilege service identity binding, Asrın will implement the AI authenticated
read adapter and bind it in the application factory.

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

The Core producer contract `core.quality-excursion.v1` is registered in this
branch. The RCA read contract remains assigned to WP-CORE-004 and must be
implemented and registered under its exact contract before AI composition.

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

#### Candidate NASA rights assessment and exact RAG binding

The NTRS records for both documents explicitly say `Work of the US Gov. Public
Use Permitted`. NASA's general terms say documents are not protected unless
noted, but warn that private contributions inside government works can remain
protected and that NASA release permission may not transfer. The NTRS metadata
data dictionary distinguishes the copyright determination from flags for
ownership, third-party material and permissions. For both snapshots,
`determinationType=GOV_PUBLIC_USE_PERMITTED` and
`containsThirdPartyMaterial=false`, while `belongsToUsGov=false` and
`thirdPartyContentCondition=NOT_SET`; the 1966 record also names Battelle and
contract funding. These conflicts are retained as review facts, not silently
resolved.

The 1974 NASA TM X-64830 has the strongest existing corpus evidence: prior
component ingestion and profile runs used the exact 2,188,401-byte source, its
SHA-256, 75 page-preserving chunks and an explicit public-use basis. Asrın's
2026-12-24 rights review in
`evidence/WP-RAG-001/NASA-19740010017-RIGHTS-REVIEW-2026-12-24.md` resolved the
metadata for bounded internal use: the NTRS public-use determination and
absence of copyright/third-party indications permit internal source retention,
text extraction, embedding, storage, retrieval and short attributed citation.
The review identity is
`sr_0ded1449ab757e6ba8ad580683eb7a1bfc816c5224d20687becab442a590f048`.
Separately copyrighted inserts remain excluded. The existing component
binding below was generated under the 2026-12-08 review and remains historical
component evidence; it is not activated by the new review:

| Binding | Exact existing component identity |
| --- | --- |
| Source | `ntrs:19740010017`, NASA TM X-64830, downloaded candidate SHA-256 `45802e731a08e096420e320ebee00e15c082a2960664b2f499ec1295860c9b9d` |
| DocumentVersion | `dv_93bfe343e92f475bbbe02fa7b00db7ad2f6c99281d0fefc4e0abb544103f7143` |
| CorpusVersion | `cv_bbe22ead92779f24b0b5caaad632b33eecae8af597035470101ba312d60d48a9` |
| RetrievalProfile | `rp_82ea08fc7c20d5670b00f6fa64ea84e61bc7db8dcea6a43b8819541b308f9666` |
| Qdrant component collection | `rag-18acfbe1a197384ffc9e2c85` |
| Encoder | `BAAI/bge-m3`, revision `694b61558aea4ae2512ed8d0e189d5cf8adc2259`, 1024-dimensional normalized vectors; profile smoke used hybrid retrieval with top-k 5 / candidate-k 20 and RRF. |

This is a reusable **component-evidence** identity, not a deployed live
registry/profile or full RAG acceptance. Retrieval quality has not been run;
the component corpus lifecycle was `REVIEWED`, not `ACTIVE`. Since an
`DocumentVersion` binds an immutable rights-review identity, the production
registry must append the new review and issue a new versioned document/corpus
binding before activation; Qdrant projection and retrieval verification remain
unrun. Rights approval does not approve candidate DEV/CAL labels; domain
relevance review remains separate.

The 1966 NASA TM X-53433 is **excluded from this exact binding**. Its NTRS
public-use label is positive evidence, but Battelle authorship/contract funding
and the metadata's contradictory ownership/permission flags leave more
uncertainty. Include it only in a separately reviewed CorpusVersion and
RetrievalProfile after a rights decision; do not mutate the existing one-doc
IDs or use its candidate judgment as accepted evaluation evidence.

#### Provider and behavior-bundle recommendation

Canonical behavior requires an explicit immutable `ProviderIdentity` bound to
an `AIBehaviorBundle`; no runtime provider/model, endpoint, credential
reference, egress decision, budget profile or accepted bundle is configured.
The concrete candidate is `REMOTE / openai / gpt-6-luna`, through the existing
explicit OpenAI-compatible HTTPS transport. Its official price page lists
standard short-context rates of $0.10 / 1M input tokens and $0.50 / 1M output
tokens. The official model overview presents Luna as the efficient, focused
high-volume model and the API platform supports structured output and tool
workflows. These are capability/pricing inputs, not an evaluation result.

Initial bounded profile for evaluation: 60-second wall time; at most 6 model
calls, 8 tool calls, 2 calls per tool, one retry, 24,000 aggregate input tokens,
4,000 output tokens, 12,000 context tokens, no asynchronous jobs, and a hard
`USD 0.02` per-run cost ceiling. At listed token rates the token maximum costs
about USD 0.0044; the higher ceiling allows bounded transport/provider overhead
and remains fail-closed. Revisit only from a measured evaluation under the
accepted protocol.

Required content-addressed bundle fields are the selected `ProviderIdentity`,
prompt digest/version, server-owned toolset version, exact retrieval-profile
ID, agent configuration digest, runtime configuration digest, and policy /
guardrail digest. No provider or model is active today. Before activation the
project lead must decide whether the bounded synthetic/sanitized RCA payload may
leave the host, and accept the model-identity policy: pin an offered immutable
model snapshot, or reject an alias that cannot be bound to a stable
server-reported revision/fingerprint. If approved, Yavuz owns only the endpoint
and protected secret-reference provisioning; no secret value belongs in this
review or repository. Asrın owns bundle content, the allowlist and evaluation.

Until those choices are explicit, the production RCA handler remains
unregistered. A deterministic provider is not a silent production default.

If any item is unavailable, keep `POST /v2/agent-runs` unregistered and return
the precise missing binding to the owner rather than substituting deterministic
or in-process test components for production.

## Owner-confirmed Simulator contract direction and policy reconciliation

Batuhan confirmed on 2026-12-24 that Simulator owns immutable world identity
and classification at world creation and is the producer for
`simulator.world-context.v1`. The proposed strict read record has exactly
`world_id`, `world_kind`, `simulation_run_id`, `branch_id`, and nullable
`parent_world_id`. The proposed top-level kinds are `PRIMARY`, `WHAT_IF`,
`REPLAY`, and `EVALUATION`; `COUNTERFACTUAL` describes a WHAT_IF purpose, while
`SYNTHETIC` is provenance or policy classification. The owner has not yet
published the producer schema/endpoint or a wire-level contract artifact.

The legacy `docs/02_System_Architecture_Specification.md` passages that listed
`COUNTERFACTUAL` as a world kind and the AI v1 tool catalog/tests' legacy
`COUNTERFACTUAL` consumer enum have been reconciled in WP-AI-003 (PR #707) to
`PRIMARY`, `WHAT_IF`, `REPLAY`, and `EVALUATION`. Consumer policy maps are
explicit and versioned. Unknown values and any world/run/branch or parent
inconsistency fail closed. `REPLAY` may never inherit `PRIMARY` execution
authority. Producer publication, RAG activation, provider evaluation/activation,
and deployment remain pending; no producer contract is being written in
Batuhan's workspace by this handoff.

Asrin's WP-AI-003 branch contains a strict read adapter for the proposed fields,
exact ActorContext world/run/branch binding, explicit mapping for the four
proposed top-level kinds, and fail-closed behavior for unknown kinds. It is
wired into the RCA composition factory through a required Simulator read port.
Its focused tests pass; this is consumer component evidence, not producer
contract publication or live acceptance.

## Zero-cost provider assessment superseding the earlier paid proposal

The project lead superseded the earlier OpenAI paid-provider proposal with a
mandatory USD 0.00 budget, no paid fallback/overage, and sanitized-synthetic
payload egress only. `evidence/WP-AI-003/FREE_PROVIDER_ASSESSMENT_2026-12-24.md`
records the official-source comparison. Groq `openai/gpt-oss-120b` is the
recommended candidate for a bounded synthetic RCA evaluation, not an activated
provider: free-plan account eligibility, no-billing configuration, exact
account quotas, data-control settings, response fingerprint, and bounded RCA
quality are not verified. Gemini 3.1 Flash-Lite is a free candidate but unpaid
terms allow product-improvement use and human review. Local inference is not
currently available in the inspected environment. No request was sent and no
secret was inspected. Keep provider activation and AIBehaviorBundle acceptance
blocked until the candidate is actually evaluated and its immutable response
fingerprint is pinned.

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
