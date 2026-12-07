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
