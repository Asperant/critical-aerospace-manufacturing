# operations-bff v1 contract (DN-UI-BFFCON, slice 1)

| Registry field | Declaration |
|---|---|
| Contract ID / version | `bff.operations-bff.v1` / v1 |
| Type / semantics | QUERY and COMMAND over HTTP described by OpenAPI 3.1; STREAMING messages as JSON Schema only |
| Semantic owner / producer | Asrın Dündar / operations-bff (contract and tested read-adapter slices) |
| Intended consumers | Command Center web application, contract tests, UI fixtures |
| OpenAPI | `operations-bff.openapi.yaml` |
| Schemas | `common`, `overview-query`, `facility-state`, `incident-timeline`, `core-order-query-http-context.v1`, `core-order-query-response.v1`, `ai-agent-run-query`, `command`, `stream-message`, `session`, `diagnostics` (`*.schema.json`) |
| Fixtures | `overview-query.normal.json`, `facility-state.normal.json`, `session.normal.json`, `diagnostics.normal.json` (SYNTHETIC TEST) |
| Authority | Presentation composition only; no MaterialHold, scheduling, approval or lifecycle authority |
| Status / dependency | Initial v1 draft with tested overview and facility-state read surfaces; not a merged CONTRACT_READY declaration |
| Security | No credentials, Oracle labels or private schemas; BFF-mediated session cookie plus CSRF token; no tokens reach the browser |
| Deprecation | None; initial version |

## Surface

| Class | Operation | Notes |
|---|---|---|
| QUERY | `GET /v1/overview` (`getManufacturingOverview`) | Manufacturing Overview "Needs Attention"; cursor pagination, `world_id` required, optional `as_of` |
| QUERY | `GET /v1/facility-state` (`getFacilityState`) | Twin-backed equipment and lot state; `world_id` required, optional `as_of` |
| QUERY | `GET /v1/ai/agent-runs/{agent_run_id}` (`readAiAgentRun`) | Cookie-authenticated persisted run query bound to exact `run_id`/`branch_id`; server binds world; nested output is RCA only with the canonical discriminator and matching world |
| QUERY | `GET /v1/incidents/timeline` (`getIncidentTimeline`) | Authenticated Automation history by exact `world_id` and `correlation_id`; read-only audit composition |
| QUERY | `GET /v1/core/worlds/{world_id}/orders/{order_id}` (`getCoreOrderQuery`) | Authenticated session and business/read-only persona; exact Core Order Query v1 via dedicated cap-operations-bff service identity |
| QUERY | `GET /v1/diagnostics` (`getDiagnostics`) | Environment, release and per-capability health (WP-UI-009); read only, UNKNOWN/NO_DATA never inferred; mounted only with health targets |
| COMMAND | `POST /v1/commands` (`submitCommand`) | Intent only; receipt is `ACCEPTED`, `REJECTED`, `CONFLICT` or `STALE`, never completion |
| SESSION | `GET /v1/session/login`, `GET /v1/session/callback`, `GET /v1/session`, `POST /v1/session/logout` | OIDC authorization-code flow run by the BFF; session query; real server-side logout |
| STREAMING | `StreamMessage` (`x-bff-streaming`) | `DELTA` and `RESYNC_REQUIRED` after the snapshot query; no path |

Every Query response carries `meta` with `revision`, `as_of`, `generated_at`,
`freshness`, `world` and per-source `sources`. `meta.freshness` is the
least-fresh source and `meta.as_of` the oldest source `as_of` (JSON Schema
cannot express this; `check_composition` in the tests does). Each attention
item keeps its own epistemic class and source freshness. There is no overall
status field. `meta.revision` is an opaque equality-only token of the composed
view, not a domain revision; the stream chains `from_revision` to it.

The facility-state view keeps lot `lifecycle_state`, `execution_state` and
`hold_state` separate. It is a read-only projection and does not grant the
browser authority to change any of those dimensions.

## BFF → Core Order Query transport

`bff.core-order-query-context.v1` is an internal HTTP metadata contract for the
existing `core.order-query.v1` operation. The BFF supplies the exact world route,
server-generated correlation ID, optional trusted causation ID, W3C `traceparent`,
and its UTC source timestamp. Core validates the metadata shape, binds the path
world, derives TraceID from `traceparent`, and records a separate Core processing
time. Context headers are metadata only; Core authorization is derived from the
verified `cap-operations-bff` access token and its exact read scope.

The BFF authenticates and authorizes the browser session before calling Core.
It never forwards browser bearer tokens or actor/role headers. Core Order Query
has no per-user row policy, so the BFF limits this route to documented
manufacturing business/read-only roles and the configured world. A missing or
unauthorized session never reaches Core.

## Authentication and ActorContext

- Scheme `browserSession`: opaque `cap_session` cookie (HttpOnly, Secure,
  SameSite Strict or Lax, bounded expiry, rotated on login). Scheme `csrfToken`:
  `X-CSRF-Token` header, required with the cookie on every `POST`. The token is
  obtained from `GET /v1/session`. There is no bearer, access or refresh token in
  any request or response.
- Anonymous or expired session on a protected operation: `401` with an
  `UnauthorizedError` (`category` `UNAUTHORIZED`), never a redirect and never
  data. A bad CSRF token or refused request: `403` `ForbiddenError`. Only
  `startLogin` and `completeLogin` are anonymous, and they return redirects.
- `x-bff-actor-context`: the actor is derived from the server-validated session
  only; `browser_supplied_fields` is empty. Roles are identity-provider claims,
  an input to backend policy and never a decision. Backends re-authorize at
  command acceptance. The browser sees the actor only as `SessionActor` and
  `ActorRef` (`derived_from` is always `SESSION`).
- Command payloads cannot carry identity: the request is closed and
  `parameters` keys at any depth may not start with an actor, user, role,
  permission, principal, identity, session or csrf name (case-insensitive).
- Login binding: `startLogin` also sets a short-lived HttpOnly `cap_login` cookie
  (Secure, SameSite=Lax, path `/v1/session`) that `completeLogin` requires and
  clears, so a callback link fed to another browser cannot log it in as someone
  else. Pending login state, the PKCE verifier and the nonce stay server side.
- Open: the SameSite value of the session cookie (Strict or Lax) and the session
  lifetimes are configuration decisions for the owner.

## Operational surface (outside the browser contract)

`GET /healthz` reports process and configuration health only (`session` ready,
`login`, `overview` and `facility_state` enabled or disabled); it calls no backend or provider and
needs no session. Every response carries `X-Correlation-Id`; error envelopes and
overview `meta.correlation_id` reuse it, it is passed to every read port, and it
is never taken from the browser. Each request writes one JSON access record
(`operations_bff.access`: method, route template, operation id, status, outcome,
duration, correlation id) and never a query string, cookie, header or body.

## Boundaries

- Browser to BFF only. No path, parameter or property names a broker, database,
  or private service API, and the OpenAPI document declares no servers.
- The stream transport (WebSocket or SSE) is an open architecture decision and
  is not pinned. The browser never reaches the event backbone.
- Actor identity, role and permissions are never request fields; the BFF takes
  them from the authenticated session and forwards them unchanged.
- Command `command_type` and `parameters` are backend-owned and forwarded
  unmodified; the BFF interprets none of them.
- Out of scope so far: concrete OIDC provider deployment, broker consumers,
  database access, the artifact access API and live integrated acceptance.
# Backend context binding

`operations_bff.backend_context` binds the authenticated session actor and
typed request metadata to the existing `core.order-query.v1` operation. It
preserves the explicit WorldID, correlation/causation/trace identifiers, and
either UTC wall-clock time or the shared `SimulationTime` type. It rejects
browser-derived authority and mismatched operation/world context.

The module is the internal BFF context adapter. It does not define an HTTP
endpoint, header encoding, wire envelope, or service credential. The current
Core context boundary is also internal and transport-free; a cross-service HTTP
serialization contract and live service authentication remain separate binding
work and are not asserted by these types or tests.
