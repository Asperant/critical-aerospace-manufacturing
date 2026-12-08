# AI Intelligence tool boundary

## Common prediction contract and publication boundary (WP-ML-005)

`ai.prediction.v1` is the common payload contract for M1, M2 and M3. It binds
each output to its target entity revision, explicit prediction time/horizon,
world and input revision, model version and ModelPackage SHA-256. Uncertainty
uses a tagged calibrated probability, interval, quantile distribution or
explicit unavailable form. `UNKNOWN` and `ABSTAIN` are distinct from numeric
predictions. The event name is `PredictionGenerated`; its metadata remains the
separate `cap event-envelope.v1` contract.

`ai_intelligence.prediction.PredictionEventPublisher` validates the payload
against the registered `ai.prediction.v1` schema, checks that the typed event
envelope names the same producer, world and target revision, then calls an
injected asynchronous publisher with subject `ai.prediction.v1` and the event
ID as message ID. `JetStreamEventPublisher` adapts a connected JetStream
context and uses that ID as `Nats-Msg-Id` for redelivery deduplication. The
application composition supplies the connected publisher; any durable outbox
is outside this boundary. A transport acknowledgement is not a manufacturing
effect. Each M1/M2/M3 inference and ModelPackage adapter must supply its model
output and exact input context before the common publisher can emit an event.

The three `prediction.m*.json` registry fixtures are synthetic contract-test
payloads. They are not model evaluation or factory evidence.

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

## Recommendation and ActionProposal boundary

`ai_intelligence.proposals` defines the versioned IC-AI-004 Recommendation and
nested ActionProposal contract. Provider output is limited to recommendation
content; the application supplies WorldID, base revision, evidence references,
ActionCatalog risk identity, policy assessment and initiating actor from trusted
run context. The proposal receives an immutable content digest, a bounded
validity window and `PROPOSAL_ONLY` authority. Schema and cross-field checks
reject command-like fields, mismatched binding, changed proposal content and
invalid validity windows. `assess_freshness` fails closed on changed world,
revision, evidence, action/policy context, proposal revision or expiry.

This package defines the contract and pure freshness boundary. It does not
persist proposals, authenticate actors, execute commands, or replace receiver
side Automation/HITL authorization and freshness checks. Those integrations
remain downstream acceptance work.

Focused checks from the repository root:

```bash
PYTHONPATH=ci:services/ai-intelligence/src uv run --project ci --locked \
  python -m pytest -c ci/pyproject.toml ci/tests/test_ai_tool_contract.py \
  services/ai-intelligence/tests -q
uv run --project ci --locked ruff check \
  ci/tests/test_ai_tool_contract.py services/ai-intelligence/src/ai_intelligence \
  services/ai-intelligence/tests
uv run --project ci --locked pyright \
  --project services/ai-intelligence/pyrightconfig.json
```

These checks exercise the local boundary and fixture-backed adapters. They do
not claim runtime integration with deployed Core, Twin, Simulator or proposal
services, nor AV-SCEN-01 acceptance.

## Deterministic orchestration core

`ai_intelligence.orchestrator.DeterministicOrchestrator` runs a trusted
`AgentTaskPolicy` through the canonical ordered phases. The provider receives
only the current phase, structured prior phase artifacts, and tool results from
that phase. It cannot choose a phase transition, budget, WorldID, tool version,
or authority. Provider tool requests contain only a tool ID and input; the
runtime binds the rest and routes each call through `ToolRegistry`.

`AgentBudgetProfile` is required at run time and has no repository defaults.
Its numeric limits and explicit cost unit must come from trusted policy. The
runtime accounts input tokens cumulatively, checks each request against the
context token budget, caps cumulative output tokens, wall time, LLM/tool calls,
per-tool calls, retries, concurrency, and cost. Retry budget is run-wide; the
catalog separately caps retries for each tool. Async-job budget accounting is
present, but the current typed-tool interface has no asynchronous-job operation.
Retries are allowed only for timeout, temporary dependency-unavailable, and
rate-limited tool results, and only when both the tool catalog and run budget
permit them.

The final output passes strict JSON Schema validation. Every reference path
declared by the task policy is checked against the run's allowed IDs; task
schemas must declare their reference paths for fabricated-reference rejection.
Run events and tool traces are in-memory, payload-minimized records; this component does
not claim durable AgentRun persistence or publish domain events. Each AgentRun
requires a trusted `ActorContext` whose AgentRun ID matches the run; the same
context reaches the registry authorizer and tool handlers. Authentication and
construction of that trusted context, task-policy selection, durable
checkpointing, task-specific RCA contracts, and AV-SCEN-01 integration remain
application integration work. This component cannot execute protected
manufacturing actions; recommendations remain proposals for Automation/HITL.
