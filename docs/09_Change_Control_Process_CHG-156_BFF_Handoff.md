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

The current AI environment factory does not register `/v2/agent-runs` because
production provider, task policy, run-grant, world-kind, operational-context,
and live rights-filtered retrieval composition are not configured. The BFF
consumer must remain disabled until the AI runtime publishes that capability
and Yavuz's exact client contract is merged. HTTP request construction and
component tests alone do not establish BFF-to-AI runtime acceptance or
AV-SCEN-03.

The integration gate must bind current BFF and AI contract versions and run a
service-authenticated request with a fresh signed actor assertion, exact
idempotent replay, changed-input conflict, output incident/world/revision
binding, retrieval-rights filtering, prompt-injection denial, and explicit
provider/runtime failure handling. No assertion here claims those integrated
checks have run.
