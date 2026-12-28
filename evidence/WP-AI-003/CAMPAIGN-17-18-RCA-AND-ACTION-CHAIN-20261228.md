# Campaign-17 / Campaign-18 RCA v2 & Action Chain Verification Evidence

- **Date:** 2026-12-28
- **Scope:** `WP-AI-003`, `WP-AI-004`, `WP-AI-005`, `WP-HITL-005`, `WP-AUTO-003`, `WP-CORE-008`, `WP-ML-002`
- **Bound Merge SHAs (`origin/main`):**
  - PR #787: `8d094aea595217f6d4bbd1cc8e8d3cb7e0bd8f07` (`fix(ai-intelligence): bind Core order query headers, RCA output token cap, and v2 evidence digests`)
  - PR #788: `35aa0b115461d1cb516bebf33530dbc5846a7e38` (`fix(ai-intelligence): bounded transient 5xx retry/backoff and canonical M1 dataset test import`)
- **Governance / Isolation:** `FINAL_TEST` remained sealed; `CAL` untouched; shared live RCA remained closed; no system configuration or other users' secret mounts accessed.

---

## 1. Isolated 6-Phase Gemini 3.5 Flash-Lite RCA v2 Run (PR #787)

### Boundary Classification
- **Real HTTP Service Integration:**
  - `POST /internal/v1/rca-operational-context/query` -> `core_api` (`200 OK`) against disposable `postgres:18.6-alpine` (Core `0001..0014` + `0001_agent_runs` migrations)
  - `POST /internal/v1/worlds/context/query` -> `simulator_api` (`200 OK`)
  - `GET /internal/v1/scheduling-snapshots/world-rca-syn-1` -> `twin_scheduling_api` (`200 OK`)
  - `GET /internal/v1/worlds/world-rca-syn-1/orders/ORD-RCA-1` -> `core_api` (`200 OK`)
  - `POST /collections/rag-9ffc81ddb6a8892d45868a48/points/query/batch` -> live read-only Qdrant (`200 OK`) using `BAAI/bge-m3`, `WEIGHTED_RRF` (`0.95/0.05`, `candidate_k=20`, `profile_id=rp_f7c4758681b8066fdad9878d447479baf20f6ed2b65caa890e12aaccd56f47de`)
  - `POST https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` (`model=gemini-3.5-flash-lite`, `/home/asrin/.config/gemini/api_key`) -> 8 audited calls (`200 OK`, `in=3515..7972`, `out=113..4113`, `cost=0`)
- **Local Test Auth Substitution:** Ephemeral RSA-2048 JWKS (`/.well-known/jwks.json`) and Ed25519 `ActorContextSigner` (isolated substitute for Keycloak).

### Observed Outcome
- `AgentRunRecord`: `state='COMPLETED'`, `failure_code=None`, `idempotent_replay=False`
- `state_history`: `('CREATED', 'AUTHORIZED', 'CONTEXT_BOUND', 'PLAN_READY', 'EVIDENCE_GATHERING', 'EVIDENCE_NORMALIZATION', 'HYPOTHESIS_GENERATION', 'COUNTER_EVIDENCE_SEARCH', 'VERIFICATION', 'RECOMMENDATION_GENERATION', 'OUTPUT_VALIDATION', 'COMPLETED')`
- Output contract: `ai.root-cause-assessment.v2`, `status='ASSESSMENT_READY'`, server-sealed `evidence_set_sha256` and `documentary_evidence_set_sha256`, real documentary chunk citations (`page:24`, `page:14`, `page:23`, `page:2`, `page:15`).

---

## 2. Isolated RCA v2 -> Proposal -> HITL -> Automation -> Core PG18 Chain

### Boundary Classification
- **Real PostgreSQL Persistence (disposable `postgres:18.6-alpine`):**
  - Core schema (`0001_domain..0014_quality_excursion_grants`) + ApprovalAudit schema (`0001_approval_records`)
  - `PostgresApprovalRecordStore.append` -> `audit.approval_records` (non-self human approver `keycloak:reviewer-yavuz` != `operator:asrin`)
  - `CoreTransitionService.place_lot_on_hold` -> `core.material_hold` (`status='ACTIVE'`) and `core.outbox` (`production.lot-held`)
- **Direct Python Component Calls (in-process, non-HTTP):**
  - `ai_intelligence.proposals.bind_recommendation` + `assess_freshness` -> `PROPOSAL_ONLY`, `CURRENT`
  - `automation.catalog.DEFAULT_CATALOG.entry("PlaceLotOnHold")` + `GuardedSubmitter.submit` -> `Decision(status=ALLOWED)` -> `SubmitOutcome(status=ACCEPTED)`
  - `automation.outcome.verify_attempt` -> `verified=True`, `twin_status='VERIFIED'` (with in-process `_CoreEffectPort` reading PG18 `core.material_hold` and `_TwinEffectPort` stub)

---

## 3. Bounded Transient Provider Retry & Canonical M1 Test Verification (PR #788)

- `uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests/test_http_provider.py services/ai-intelligence/tests/test_agent_provider_gateway.py services/ai-intelligence/tests/test_openai_chat_payload.py services/ai-intelligence/tests/test_m1_milling_dataset.py -q` -> `41 passed in 2.33s`
- `ruff format --check`, `ruff check`, `pyright` -> `0 errors, 0 warnings`
- `analysis_consumer.analyze_baseline_runs_v1` -> `schema='cap.research-analysis-consumption/v1'`, `holm_adjusted_p_values={'recall_at_5': '0.012'}`
