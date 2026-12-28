# WP-RAG-004 provider-context integration slice

- Source revision: `e0444d388a8accffd494bee41c8812c457202986`
- Runtime: local Qdrant `:memory:` test fixture; no external provider or live corpus
- Focused command: `uv run --project services/ai-intelligence pytest -q services/ai-intelligence/tests/test_rag_access.py services/ai-intelligence/tests/test_rag_prompt_injection.py`
- Focused result: 7 passed. The existing Qdrant in-memory payload-index warning was emitted.
- Static checks: Ruff passed for the changed AI RAG modules/tests; AI service Pyright reported 0 errors, 0 warnings, 0 informations.

The injection test indexes a canonical test CorpusVersion, queries through `PolicyBoundRetriever`, resolves the Qdrant hit through `CitationResolver`, and passes that retrieved provider context through the real deterministic orchestration boundary. A provider test double deliberately follows the injected instruction and requests `sim.recovery.counterfactual`; the trusted per-run tool allowlist rejects the call before dispatch. The same source and focused run also cover rights filtering and citation/content SHA-256 binding.

This records a real focused code-path test with test fixtures. It is not live provider acceptance, production corpus evaluation, provider accuracy evidence, AV-SCEN-01 evidence, or full WP-RAG-004 completion. A full AI service test collection was attempted and stopped at an existing collection error: `test_m1_milling_dataset.py` cannot import `m1_milling_dataset` in this invocation. No passing claim is made for that full suite.
