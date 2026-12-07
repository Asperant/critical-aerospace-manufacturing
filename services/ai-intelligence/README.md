# AI Intelligence tool boundary

`ai_intelligence.tool_registry.ToolRegistry` loads the existing versioned
`ai.tool-interface.v1` contract and binds its exact four tool identities to a
fixed runtime catalog. Dispatch checks schema, identity/version, authority,
world scope, the trusted per-run tool allowlist and a receiver-side policy
callback before calling a handler. It validates returned payloads against the
owning producer contract or the local reference schema.

The model-facing request does not select a backend. The service composition
layer supplies `ToolClientPorts` implementations for Core order reads, Twin
scheduling snapshots, counterfactual simulation and AI proposal persistence.
The ports use typed request dataclasses and preserve `ToolContext` for the
receiving service's own identity and authorization checks. They deliberately do
not define HTTP paths or credentials: those producers do not currently expose a
complete agreed AI-facing transport surface. An unbound port returns
`DEPENDENCY_UNAVAILABLE` through the registry.

The registry does not retry handlers, and applies each catalog timeout. Policy
errors fail closed. Handler errors are mapped to the declared status set with
payload-free, sanitized error codes. A proposal returns only a proposal
reference bound to its world, base revision and evidence references; it is not
an approval, executable command or manufacturing state change. A tool result is
not evidence by itself.

The AI boundary contains no shell, arbitrary SQL, dynamic tool discovery,
Oracle access or primary manufacturing mutation capability. The exact TaskType
catalog and permission vocabulary remain governed by the architecture's open
decisions; the per-run allowlist and authorizer must be supplied from trusted
AgentPolicy/ActorContext by the application composition layer.

Focused checks from the repository root:

```bash
PYTHONPATH=ci:services/ai-intelligence/src uv run --project ci --locked \
  python -m pytest ci/tests/test_ai_tool_contract.py -q
uv run --project ci --locked ruff check \
  ci/tests/test_ai_tool_contract.py services/ai-intelligence/src/ai_intelligence
uv run --project ci --locked pyright \
  --project services/ai-intelligence/pyrightconfig.json
```

These checks exercise the local boundary and fixture-backed adapters. They do
not claim runtime integration with deployed Core, Twin, Simulator or proposal
services, nor AV-SCEN-01 acceptance.


## Provider identity and deterministic path

`ai_intelligence.behavior.AIBehaviorBundle` binds provider/model identity to
versioned prompt, toolset, retrieval, agent, runtime and guardrail configuration.
Its content-addressed version changes when any constituent changes. The identity
records a configured model alias separately from an optional provider-reported
revision; it does not claim that an alias identifies immutable weights.

`ai_intelligence.provider.ProviderGateway` is the provider-neutral call boundary.
Remote and local adapters are injected through `LLMProvider`; this package adds
no provider SDK, endpoint, credential source or default provider. Before a call,
`EgressAuditor` requires a source and explicit secret, Oracle and rights-policy
attestation for every JSON leaf. The audit sink receives a payload digest and
stable finding codes, never payload values. Denied payloads do not reach an
adapter. The attestation must come from trusted source/rights metadata; this
module does not classify arbitrary source text or decide data rights. Until a
trusted classifier and approved provider adapter are wired by application
composition, remote provider use is not production-ready.

`DeterministicTriageBaseline` provides a no-LLM path over already classified
`ANOMALOUS`, `NORMAL` or `UNKNOWN` evidence signals. It can request review, report
that supplied signals are normal, or abstain for insufficient evidence. It does
not infer root causes, create proposals or represent simulated signals as factory
truth.

The gateway returns provider/model identity, behavior-bundle version, timestamps,
request digest and raw response for a caller-owned evaluation recorder. This
package does not persist raw outputs or claim the repeated-trial and aggregate
uncertainty evidence required by `NFR-REP-009`; those formal evaluation records
remain an integration/evidence obligation.
