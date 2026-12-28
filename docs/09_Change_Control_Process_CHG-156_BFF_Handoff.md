# CHG-156 — Operations BFF consumer handoff

This is the Asrin-owned consumer handoff for Yavuz's Operations BFF work. It
does not assign BFF implementation or identity provisioning to Asrin.

## Published contract binding

- Request: `ai.rca-invocation.v2`
- Result envelope: `ai.application-run.v1`
- RCA output: `ai.root-cause-assessment.v2`
- AI route: `POST /v2/agent-runs`
- Service client: `cap-operations-bff`
- Audience: `ai-intelligence-service`
- Required exact service scope: `ai:agent-run:create`

The JSON request carries `agent_run_id`, `world_id`, `run_id`, `branch_id`,
`correlation_id`, `idempotency_key`, `task_type`, and `input_context`. The strict
v2 input context is limited to `incident_id`, `base_revision`, and
`retrieval_query`. The BFF must not send evidence, citations, tools, policy,
actor roles, or retrieval-profile selection.

## Authenticated headers and binding

- `Authorization`: service token for the exact client, audience, and scope above.
- `X-Cap-Actor-Context`: signed BFF assertion derived from the authenticated
  session and bound to the exact `world_id`, `run_id`, `branch_id`, and
  `correlation_id` in the request.
- `traceparent`: valid W3C trace context, propagated unchanged.
- `X-Cap-Causation-ID`: optional nonblank causal message identifier.

Use one stable idempotency key for retries of the identical request. A retry
with a changed body or actor binding is a conflict. The durable response is
`ai.application-run.v1`; consumers inspect its `state`, `output`, and
`failure_code`. RCA output must preserve the request's incident, world, and
base revision. Recommendation is not execution and this endpoint grants no
protected-action authority.

## Deployment and acceptance boundary

The versioned route binding and server-side composition components are merged:

- `POST /v2/agent-runs` validates `ai.rca-invocation.v2`, verifies the service
  token and signed ActorContext, persists an idempotent run, and invokes a
  handler only when a trusted handler is supplied (PR #689).
- The RCA caller composes the v2 output policy, required tool-backed
  counter-evidence phase, fixed read/simulate tool allowlist, and request-scoped
  run-grant broker (PR #695 and PR #694).
- The rights-filtered documentary retrieval caller is bound to a
  server-selected retrieval profile and canonical citation resolver (PR #688).
- The provider gateway is bridged to the bounded orchestrator contract (PR
  #693).

These are component seams. `app_from_environment()` still does not supply the
RCA handler, and the production composition lacks a configured live provider
transport, rights-reviewed canonical corpus binding, Qdrant retrieval source,
operational-context resolver, and world-kind resolver. No test double or
in-process test source is an acceptable substitute for these runtime bindings.
The BFF consumer must remain disabled until Asrin's production AI composition
registers the route and Yavuz's exact service client capability is provisioned
and read back. HTTP request construction and component tests alone do not
establish BFF-to-AI runtime acceptance or AV-SCEN-03.

### Runtime handoff

Asrin owns the AI-side handler composition and must provide these trusted
runtime ports before enabling the route:

1. A configured `LLMProvider` whose immutable provider identity matches its
   `AIBehaviorBundle`, routed through the existing `ProviderGateway` egress
   audit and invocation record sink.
2. A `RcaDocumentaryContextSource` bound to one exact, rights-approved
   `RetrievalProfile`, a canonical `CorpusVersion`, current rights metadata,
   and the Qdrant projection. Request bodies may provide only `retrieval_query`.
3. Operational-context and world-kind resolvers that bind returned evidence to
   the authenticated request's world, run, branch, incident, and base revision.
4. A request-scoped `RequestScopedRunGrantBroker` bound around only that
   authenticated invocation, with its server-owned policy version and tool
   allowlist.

Yavuz owns AI service deployment, secret delivery, network reachability, and
runtime health wiring. The service must receive the provider, registry, Qdrant,
Core, Twin, Keycloak verification, and database settings through the approved
host deployment path; this handoff does not authorize a new secret, identity,
provider, or service contract. Yavuz's `cap-operations-bff` identity grant
remains separate from the AI service's downstream read identities.

The canonical corpus currently has no approved production profile bound for
this route. Candidate documents awaiting rights review remain ineligible. The
RCA route must fail closed until a legitimate corpus snapshot is reviewed and
bound; it must not silently run without documentary context.

The integration gate must bind current BFF and AI contract versions and run a
service-authenticated request with a fresh signed actor assertion, exact
idempotent replay, changed-input conflict, output incident/world/revision
binding, live Qdrant retrieval under current rights, prompt-injection denial,
and explicit provider/runtime failure handling. No assertion here claims those
integrated checks have run.
