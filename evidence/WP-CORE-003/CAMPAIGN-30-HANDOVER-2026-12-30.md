# Campaign-30 Handover & Governance Blocker Record

Date: 2026-12-30
Author: Autonomous Engineering Continuation (Asrın)
Canonical `origin/main`: `a8c4fd5f` (`[WP-CICD-004] Lock pyarrow 26.0.1 in the MLflow image (#811)`)

## 1. Updated Campaign Status

- **Campaign-29 (PR #813):** Verified complete and green (`OPEN`, awaiting authorized merge).
  - Branch: `wp/WP-CORE-003-hitl-facts-align`
  - Worktree: `/srv/ailab/workspaces/asrin/c29-core003-hitl-facts-align`
  - Head SHA: `ead11f1dbb4332676628d787272adb35264429fc`
  - Commits:
    - `cb39ef171663aad2b798ca98c251921ef212c523` — `fix(WP-CORE-003): align schedule activation HITL adapter and AuthorityPolicy`
    - `ead11f1dbb4332676628d787272adb35264429fc` — `fix(ci): align authority policy dependency locks`
  - PR URL: https://github.com/Asperant/critical-aerospace-manufacturing/pull/813
  - CI Run: https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/52783490218 (`12 PASS`, `0 FAIL`, `3 SKIPPED`: `ci/t1-integration`, `release/release-manifest`, `release/publish`)
  - Local verification: 97 focused tests (`test_core_schedule_activation_http.py`, `test_core_schedule_activation.py`, `test_schedule_activation.py`, `test_policy.py`) + 17 `test_core_order_query_http.py` + `uv sync --project ci --locked --offline` + `check_supply_chain.py locks --check` + `ruff check` / `ruff format --check` all passed.
  - Note: `mergeStateStatus` is `BEHIND` by 1 commit (`a8c4fd5f`); PR #813 was intentionally left open and unmodified.
- **Campaign-30 (Phases A, B, C):** All three remaining phases are **BLOCKED** by missing C2 / CR-2/CR-3 / WP scope approvals. Per strict governance rules, no unapproved IAM, contract, migration, or code changes were implemented.

## 2. Completed and Pending WP List

| WP | Status | Scope / Notes |
|---|---|---|
| `WP-CORE-003` (PR #813) | **MERGE_READY (Open PR)** | HITL `schedule-approval-decision-query.response.v1` adapter alignment + `AuthorityPolicy` resolution + CI/supply-chain locks. |
| `WP-SEC-002` (Phase A) | **BLOCKED (Approval Required)** | Granting `simulator:world-context:read` to `cap-core-schedule-activation-facts-reader` + Simulator `CAP_SERVICE_AUTH_ALLOWED_CLIENTS` update. |
| `WP-CORE-003` (Phase B) | **BLOCKED (Approval + Phase A Required)** | `CurrentScheduleSource` (`source_revision_id` + `source_digest`), ordered `FOR SHARE`, two-phase TX, `CONSUMING`/`COMMITTED`, `40001`/`40P01` retry, `approval-verification-request.v2` `ActivateSchedule@v1` variant. |
| `WP-VALID-001` / New WP (Phase C) | **BLOCKED (WP/CHG Decision Required)** | Durable Validator Evidence API/store, `VALID` production (`plan_digest_integrity: VERIFIED`, `run_id`/`branch_id`/`active_schedule_*`), and subset validation. |

## 3. Required CHG / CTRL Decisions (Exact Decision Packages)

### Decision 1 — Phase A (`WP-SEC-002`, C2 / CR-2 or CR-3)
- **Why blocked:** `CHG-138` only granted `scheduler:dispatch-facts:read`, `validator:schedule-evidence:read`, `hitl:approval:read` to `cap-core-schedule-activation-facts-reader`. `CHG-157` only granted `simulator:world-context:read` to `cap-ai-intelligence`.
- **Required approval:** Project Lead + `WP-SEC-002` (Yavuz Gümüş) + `WP-SIM-*` (Batuhan Kaya).
- **Exact scope to approve:**
  - Add optional scope `simulator:world-context:read` (`audience: manufacturing-simulator`) to `cap-core-schedule-activation-facts-reader` in `infra/compose/service_clients.json` and `infra/compose/service_identities.json`.
  - Add `cap-core-schedule-activation-facts-reader` to Simulator's `CAP_SERVICE_AUTH_ALLOWED_CLIENTS` in `infra/compose/stack.sh`.
  - Update `tools/demo-runtime/src/cap_demo_runtime/service_auth.py` with a single-scope `ClientCredentialsProvider` for `simulator:world-context:read` and add positive/negative tests in `infra/compose/tests/` and `tools/demo-runtime/tests/`.

### Decision 2 — Phase B (`WP-CORE-003`, C2)
- **Why blocked:**
  1. Depends on Decision 1 (`simulator:world-context:read`).
  2. `approval-verification-request.v2.schema.json` currently requires lot-specific fields (`directive_id`, `target`, `target_scope`, `expected_revision`, `route_visit_id`, `operation_id`), rejecting `ActivateSchedule@v1` bindings.
  3. `source_revision_id` (`rev-fp-v1:...` entity revision-vector fingerprint) + `source_digest` (full canonical world cut `sha256:...`) and two-phase TX + `CONSUMING`/`COMMITTED` + `40001`/`40P01` bounded retry (`max_attempts=3`) require C2 behavioral alignment across `CHG-095` and `CHG-091`.
- **Known architectural boundary:** `REPEATABLE READ` + ordered `FOR SHARE` (`equipment -> production_order -> production_order_state -> route_visit -> lot -> lot_state`) prevents concurrent `UPDATE`/`DELETE` write skew, but does **not** prevent phantom `INSERT`s without a global mutation lock or `SERIALIZABLE` across all Core writers.

### Decision 3 — Phase C (`WP-VALID-001` / New WP, C2 / C3)
- **Why blocked:** `CHG-091` is strictly limited to an additive Validator-owned evidence artifact (`INCOMPLETE`/`INVALID`, no HTTP API or durable store).
- **Required approval:** Project Lead WP assignment + C2 CHG covering:
  - Durable Validator evidence store & authenticated `GET /internal/v1/schedule-validation-evidence/{evidence_id}` (`validator:schedule-evidence:read`),
  - `source_binding.source_revision_id` + `run_id`/`branch_id`/`active_schedule_*` + `plan_digest_integrity: VERIFIED`,
  - Strict subset validation of `RecoveryPlan` `(lot_id, visit_id, equipment_id)` against Core's full canonical world cut.

## 4. Exact Next Recommended Engineering Actions

1. **Merge PR #813** (after authorized review/merge decision; optionally update branch from `origin/main` `a8c4fd5f` if branch protection requires up-to-date head).
2. **Approve Decision 1 (`WP-SEC-002` C2 CHG)**, **Decision 2 (`WP-CORE-003` C2 CHG)**, and **Decision 3 (Validator Store WP + C2 CHG)**.
3. **Execute Phase A → Phase B → Phase C** in order on dedicated WP branches from `origin/main`.
