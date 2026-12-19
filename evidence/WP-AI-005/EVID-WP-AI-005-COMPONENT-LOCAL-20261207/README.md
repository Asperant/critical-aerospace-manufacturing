# WP-AI-005 local component evidence

Source revision: `80aaeb063307c8f9d00ded0279cd0f48395c1bb5` (base main included: `a4017685f1b392efb154980b328a674697ab5cdf`).

The provider boundary, behavior identity, field-level egress gate and deterministic
triage baseline passed 40 combined tool-contract/provider tests, Ruff, formatting,
and focused Pyright. `projectctl startability WP-AI-005` returned `STARTABLE`;
`projectctl validate` exited successfully with existing requirement-field
advisories.

The behavior bundle is content-addressed from configured provider/model and
versioned prompt/tool/retrieval/agent/runtime/guardrail references. The egress
gateway requires explicit per-field source, secret, Oracle and rights attestations,
records a value-free audit binding, and does not call a provider on denial. These
attestations must come from trusted upstream classification; this component does
not classify arbitrary text or establish the source facts. The triage baseline
uses supplied signal labels and reports review/no-anomaly/insufficient-evidence;
it does not infer causes or claim factory truth.

The test-strategy validator is blocked because
`services/ai-intelligence/tests/test_provider_baseline.py` is not registered. The
shared `ci/test-strategy.json` was left unchanged while open PR #180 has a
conflicting edit. GitHub CI and integration scenarios were not run, and no PR
was opened. No external provider request, repeated-trial study or aggregate
uncertainty evidence was produced.

This is local component evidence only; it does not establish WP completion.
Trusted rights/secret classification, durable audit integration, an approved
provider adapter, AV-SCEN-11, E2E-01, BENCH-RQ1-001 and INSP-REP-LLM remain
pending. Exact command outputs are in `../LOCAL-RUN-WP-AI-005-20261207/`.
