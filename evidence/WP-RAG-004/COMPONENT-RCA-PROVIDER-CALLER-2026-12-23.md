# WP-RAG-004 component caller check

The new `RcaProviderCaller` runs a server-selected `RcaDocumentaryContextSource` before the existing AI orchestrator, adds the resolved documents under the `documentary_context` field, and rejects caller-supplied documentary context. Retrieval exceptions propagate; there is no retrieval-free fallback.

## Verification

- Command: `uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests/test_rag_access.py services/ai-intelligence/tests/test_rag_prompt_injection.py -q`
- Result: 7 passed.
- Boundary exercised: Qdrant in-memory retrieval applied the current rights/effectivity filter and resolved citations; a test provider then followed malicious retrieved instructions and attempted a tool outside the run's allowed tool IDs. The orchestrator returned `AUTHORIZATION_BLOCKED` and recorded no tool call.
- Negative path: caller-supplied `documentary_context` was rejected before a second retrieval.
- Static checks: Ruff check and format check passed; AI Intelligence Pyright reported 0 errors, 0 warnings, and 0 informations.

## Evidence boundary

This is an in-process component check with Qdrant `:memory:` and a provider test double. It does not establish an authenticated `/v2/agent-runs` HTTP path, a live Qdrant service/profile, a configured production provider, runtime credentials, or integrated WP-RAG-004 acceptance. The caller is the server-owned retrieval-to-orchestrator component intended for the later authenticated application route.
