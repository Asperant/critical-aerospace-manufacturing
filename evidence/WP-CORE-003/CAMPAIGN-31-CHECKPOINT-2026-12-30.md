# Campaign-31 Checkpoint

Date: 2026-12-30
Canonical `origin/main`: `a8c4fd5f` (`[WP-CICD-004] Lock pyarrow 26.0.1 in the MLflow image (#811)`)

## 1. Priority 1 — PR #813 (`wp/WP-CORE-003-hitl-facts-align`)
- Synced `origin/main` (`a8c4fd5f`) into `wp/WP-CORE-003-hitl-facts-align` via fast/lossless merge commit `115ed0331058f83a0d3078ac5c605a823c1fc865`.
- Local verification after merge: `uv sync --project ci --locked --offline` passed, `check_supply_chain.py locks --check` passed, `97` focused tests passed (`1.73s`), `ruff check` passed.
- Pushed `115ed033` to `origin/wp/WP-CORE-003-hitl-facts-align`; PR #813 remains `OPEN` and merge-ready (not merged).

## 2. Priority 2 — Canonical Draft CHG Records Prepared (`decision: DRAFT`, `status: DRAFT`)
- **`09_change/CHG-160.yaml`** (`WP-SEC-002`, C2 / CR-3): Core `cap-core-schedule-activation-facts-reader` → `simulator:world-context:read` exact-scope read + Simulator `CAP_SERVICE_AUTH_ALLOWED_CLIENTS`. Requires Yavuz Gümüş, Batuhan Kaya, and Project Lead approval.
- **`09_change/CHG-161.yaml`** (`WP-CORE-003 / WP-HITL-005`, C2 / CR-3): `CurrentScheduleSource` (`source_revision_id` + `source_digest`), two-phase TX separation, ordered `FOR SHARE` with bounded `40001`/`40P01` retry, `CONSUMING`/`COMMITTED` intent, and `approval-verification-request.v2` `ActivateSchedule@v1` `oneOf` variant. Requires `CHG-160` + Project Lead / Asrın Dündar / Batuhan Kaya approval.
- **`09_change/CHG-162.yaml`** (`WP-VALID-001`, C2 / CR-2): Durable Validator Evidence API/store, `VALID` production (`plan_digest_integrity: VERIFIED`, `run_id`/`branch_id`/`active_schedule_*`), and strict subset validation. Requires Project Lead WP ownership decision + Batuhan Kaya / Asrın Dündar approval.
- Validated with `projectctl validate` (exit code 0).

## 3. Remaining Blocked Technical Work
- **Phase A (`WP-SEC-002`):** Blocked on `CHG-160` approval.
- **Phase B (`WP-CORE-003`):** Blocked on `CHG-160` + `CHG-161` approval.
- **Phase C (`WP-VALID-001` / new WP):** Blocked on `CHG-162` + Project Lead WP ownership decision.
