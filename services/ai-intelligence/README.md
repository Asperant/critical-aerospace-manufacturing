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

`load_m1_model_package` verifies the trusted expected package digest, artifact
digest, M1 schema version, estimator lineage and calibration binding before it
reconstructs the calibrated predictor. `M1PredictionAdapter` maps one exact
target/horizon and caller-supplied revision-bound feature context into the
common M1 prediction shape. It rejects unknown targets and mismatched
simulation-run bindings. The adapter does not resolve artifact references or
choose the trusted package digest; deployment composition supplies those
inputs, and `PredictionRuntime` plus the event publisher remains the final
schema and envelope boundary.

`ai_intelligence.predictive.runtime_composition.compose_prediction_runtime`
is the production wiring point: deployment supplies adapters built from
digest-verified ModelPackages and an already connected, authorized JetStream
context. The factory loads the registered `ai.prediction.v1` declaration and
installs the JetStream event-ID deduplication adapter. Missing model families
remain unavailable and fail closed. It does not resolve package references,
select registry stages, create credentials, or infer features from raw events.

The three `prediction.m*.json` registry fixtures are synthetic contract-test
payloads. They are not model evaluation or factory evidence.

## M2 Simulator v3 export validation (WP-ML-003)

Validate an immutable export without training or rewriting its files:

```bash
PYTHONPATH=ci:services/ai-intelligence/src uv run --project ci --locked \
  python services/ai-intelligence/scripts/validate_history_v3_export.py \
  --export-dir /path/to/export
```

The JSON summary reports the current v3 schema result, exact manifest and event
stream SHA-256 values, and each run's scenario, revision, world, run and branch
bindings. Schema validity and M2 binding readiness are reported separately;
`--require-m2-bindings` returns a nonzero status when binding gaps remain. This
command does not assess nominal-work-profile readiness, training eligibility or
dataset quality, and it does not modify the export.

After a fresh export passes the M2 binding gate and its nominal-work profile
matches that export's scenario and route revisions, the M2 history runner can
optionally register its immutable packages as candidate Model Versions in MLflow
with `--mlflow-register-candidates --mlflow-registry-name-prefix <name>`. This
requires MLflow tracking to be configured. Registration is opt-in and records
the exact run, package, dataset, split, export, and profile hashes. It assigns no
stage or alias, and does not authorize promotion or deployment. Default training
only logs run lineage and package artifacts.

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
receiving service's own identity and authorization checks. The authenticated
Core and Twin HTTP adapters bind the published producer paths and contracts;
their base URLs and scoped credentials remain explicit runtime inputs. An
unbound port returns `DEPENDENCY_UNAVAILABLE` through the registry.

`compose_authenticated_ai_tool_runtime` assembles those Core and Twin adapters
with the fixed catalog. `compose_ai_tool_runtime_from_environment` binds the
CHG-118 `cap-ai-core-reader` credential and the canonical CHG-100
`cap-ai-intelligence` Twin credential, and requires explicit Core/Twin service
URLs. `RunScopedToolAuthorizer` checks a server-derived, expiring grant against
the exact AgentRun, actor subject, task, world and complete tool allowlist on
every dispatch. Its grant resolver is an application-owned trusted policy
store; request and model fields cannot create a grant. Missing, expired,
unavailable or mismatched grants deny before a service token is requested.
Simulator and proposal adapters remain optional injected ports. Local tests
verify assembly and authenticated query transport through mock HTTP transports;
DEP-067 remains open until exact live service identity grants and authenticated
integration evidence are available.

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

`ai_intelligence.http_provider.OpenAICompatibleHttpProvider` is an explicitly
configured transport adapter for Chat Completions compatible endpoints. It has
no endpoint, model, or credential defaults, sends the already audited canonical
payload bytes unchanged, disables redirects, rejects response model mismatches,
and maps provider errors to payload-free codes. Deployment composition must
provide the exact provider identity, endpoint, secret source where required,
and token-price policy. The adapter does not select or approve a provider/model,
construct prompts, attest payload rights, or make remote use production-ready.
For FR-AI-011 it returns the configured provider/model identity to the gateway;
the gateway remains responsible for binding the full BehaviorBundle. The
adapter alone does not satisfy NFR-REP-009 repeated-trial characterization or
NFR-SEC-009 payload classification; each still requires its existing trusted
composition and evidence path.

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

## Free-provider pool quota configuration

The opt-in `CAP_AI_PROVIDER_KIND=pool` configuration evaluates Gemini before
Groq and keeps the selected provider pinned for one tracked run. The only
verified Gemini candidate is `gemini-3.5-flash-lite`; Groq GPT-OSS 120B is the
final eligible free fallback. Do not add other Gemini models until their
project access and free-tier eligibility are verified.

For the verified Gemini project, the Free-tier dashboard showed 15 RPM,
250,000 input TPM, and 500 RPD. Google did not display a TPD limit. The runtime
still requires `CAP_AI_GEMINI_FREE_TPD`, so configure it as `20000000` and treat
it solely as a local application safety cap, not as a Google quota. The
application applies rolling 60-second and 24-hour windows. The rolling daily
window is intentionally stricter than Google's RPD reset at midnight Pacific;
it can delay requests after that reset but will not grant quota early.

Quota state files must live on persistent storage. The guard serializes
reservations within one process and rejects malformed persisted state at
startup. The current implementation does not coordinate quota reservations
across multiple processes or replicas; keep the AI service to one worker and
one replica while using this local accounting.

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

## BGE-M3 dense retrieval profile

`ai_intelligence.rag.bge_m3.BgeM3DenseEncoder` implements the owner-approved
OD-RAG-02 initial dense profile. It pins the BAAI/bge-m3 model revision and
verifies the local weight and tokenizer artifacts before inference. The
model/profile identity binds that revision, software versions, normalization,
sequence length, and bounded batch/thread settings. Install its optional
`rag-bge-m3` dependency set from the locked AI Intelligence project when using
this encoder; inference runs locally on CPU with batch size 2, two Torch
threads, and a 512-token maximum.

`QdrantRetriever` combines the existing lexical sparse representation with the
normalized dense vector using Qdrant-native reciprocal-rank fusion. Retrieval
still requires the exact `CorpusVersion`, `RetrievalProfile`, and rights/lifecycle
eligibility policy. The bounded Qdrant smoke is operational evidence only; it
does not establish relevance quality or acceptance. The approved DEV/CAL
relevance partition is required for that evaluation, and FINAL remains isolated.

## Prediction publication runtime

`connect_prediction_runtime_from_environment()` opens a JetStream connection
using the dedicated `cap-ai-predictions` NATS user, then composes the
`ai.prediction.v1` validator and publisher. Runtime configuration must set
`CAP_AI_NATS_URL` to a credential-bearing `nats://cap-ai-predictions:<secret>@nats:4222`
URL without logging its value, `CAP_AI_PREDICTION_STREAM=AI_PREDICTIONS`, and
`CAP_AI_PREDICTION_SUBJECT=ai.prediction.v1`. The one-shot platform provisioner
creates the stream before the AI service starts; the publisher does not create
or mutate streams. The returned `ConnectedPredictionRuntime` owns the NATS
connection and must be closed with `aclose()` during service shutdown.

Adapters must be built from digest-verified model packages supplied by the
deployment configuration. This connector neither selects a `latest` model nor
promotes or deploys a package. Stream acknowledgement records broker acceptance,
not a canonical manufacturing effect.
