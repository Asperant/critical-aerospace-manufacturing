# WP-RAG-004 provider-context integration slice

- Source revision: `990938478fecacfabd61efd3e6021e2e0111b4ef`
- Runtime: local Qdrant `:memory:` test fixture; no external provider or live corpus
- Focused command: `uv run --project services/ai-intelligence pytest -q services/ai-intelligence/tests/test_rag_access.py services/ai-intelligence/tests/test_rag_prompt_injection.py`
- Focused result: 7 passed. The existing Qdrant in-memory payload-index warning was emitted.
- Static checks: Ruff passed for the changed AI RAG modules/tests; AI service Pyright reported 0 errors, 0 warnings, 0 informations.

The retrieval integration test indexes a canonical test CorpusVersion, queries through `PolicyBoundRetriever`, resolves Qdrant hits through `CitationResolver`, and checks that the same citation ID and SHA-256 bind the untrusted document data. The prompt-injection test uses a provider test double that deliberately follows an injected instruction and requests `sim.recovery.counterfactual`; the trusted per-run tool allowlist rejects the call before dispatch.

This records a real focused code-path test with test fixtures. It is not live provider acceptance, production corpus evaluation, provider accuracy evidence, AV-SCEN-01 evidence, or full WP-RAG-004 completion. A full AI service test collection was attempted and stopped at an existing collection error: `test_m1_milling_dataset.py` cannot import `m1_milling_dataset` in this invocation. No passing claim is made for that full suite.
