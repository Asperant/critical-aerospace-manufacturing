# WP-CORE-001 current-main verification — 2026-12-07

Source main: `b2a659458d6bc8e86ed2438830d78d22db875a4f`. Technical implementation closure: PR #264, merge `a5d1919efa1fc07baa9abee48e87ed9852f48d76`. Requirements: FR-CORE-001, FR-CORE-002, FR-CORE-013.

## Verification at exact source main

- Core HTTP context boundary tests: **14 passed in 0.62 seconds**.
- Real PostgreSQL 18 persistence-to-read-only-query tests: **3 passed in 2.28 seconds**, including normal and re-entrant route fixtures and explicit missing-order handling.
- Trace registry validation: **PASS**, no findings across TL-01 through TL-12.
- Trace drift against docs/03 §17: **PASS**, no drift.
- Source identity check: `git diff --quiet 017c88d66e4243f48f5b5f8ae5ce627ca35c5c15..b2a659458d6bc8e86ed2438830d78d22db875a4f -- services/manufacturing-core packages/contracts` exited 0. The complete Core test run remains in [the earlier run record](RUN-CORE-001-CURRENT-MAIN-20261207.json): 438 non-integration tests passed and 118 PostgreSQL persistence integration tests passed at source `017c88d`.

The new run record is [RUN-CORE-001-CURRENT-MAIN-B2A-20261207.json](RUN-CORE-001-CURRENT-MAIN-B2A-20261207.json). PostgreSQL and NATS used digest-pinned disposable CI images on loopback. The fixture created and dropped uniquely named databases and roles; both containers were removed after the run.

## Exact-main CI

All required workflows succeeded on `b2a659458d6bc8e86ed2438830d78d22db875a4f`:

- CI: [47807853193](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47807853193)
- projectctl-full-regression: [47807853242](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47807853242)
- release: [47807853303](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47807853303)

## Acceptance boundary

The Core-owned domain, query contract, trusted internal context binding, and real persistence query behavior are verified. This does not evidence a live Operations BFF-to-Core transport exchange, WP-EVT-002 integrated propagation, no-fixture F0 AV-SCEN/E2E acceptance, deployed service-identity acceptance, or EV-L5. These remain outside this WP's local Core boundary and **DOD-WP-05 stays PENDING** until the owning integration provides that evidence. No real-factory behavior is claimed.
