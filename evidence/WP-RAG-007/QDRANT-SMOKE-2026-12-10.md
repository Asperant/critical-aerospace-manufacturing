# WP-RAG-007 real Qdrant smoke

- Result: **PASS** — one live Qdrant integration test passed.
- Service: pinned `qdrant/qdrant:v1.19.2` container, isolated on an ephemeral loopback port with a generated, unrecorded API key.
- Test: `services/ai-intelligence/tests/test_rag_evaluation.py::test_live_qdrant_index_and_policy_bound_retrieval`.
- Run: `uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests/test_rag_evaluation.py -m integration -q`.
- Outcome: 1 passed, 2 deselected, 36.27 seconds. The test wrote the fixture point, retrieved it through the rights/effectivity policy wrapper, and deleted its collection.
- The CI smoke client timeout is 30 seconds to allow cold-start payload-index creation; this run is not a retrieval-latency measurement.

This smoke proves the Qdrant adapter can create/index/query/clean up against the pinned server. It uses a synthetic fixture and is not evidence of production corpus readiness, production embedding-model authorization, benchmark quality, final-corpus recovery time, or WP-RAG-007 DONE.
