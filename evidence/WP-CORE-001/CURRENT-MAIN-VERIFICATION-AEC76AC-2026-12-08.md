# WP-CORE-001 exact current-main verification — 2026-12-08

Owner: Asrın Dündar. Exact current main: `aec76ac036412bcd2062616ddcbcae5248bc514f`. Technical implementation closure: PR #264, merge `a5d1919efa1fc07baa9abee48e87ed9852f48d76`. This is a WP-scoped evidence refresh; product code and canonical transport semantics did not change.

## Required current-main workflows

- `ci`: run 47984978259 — SUCCESS at `aec76ac036412bcd2062616ddcbcae5248bc514f`. T1 unit, static and contract passed; T1 integration was skipped by scope; `ci-gate` passed.
- `projectctl-full-regression`: run 47984978232 — SUCCESS at `aec76ac036412bcd2062616ddcbcae5248bc514f`.
- `release`: run 47984978247 — SUCCESS at `aec76ac036412bcd2062616ddcbcae5248bc514f`.
- `cap_trace validate --json`: PASS, 12 checks, zero findings.
- `cap_trace drift --strict`: PASS, no drift.

## Focused real Core acceptance

The existing REAL test run at source main `e8ce42972ba54dfa7731f81b25b55adf396ef9da` passed 48 focused context/query contract tests and 3 actual PostgreSQL 18.6 acceptance tests. Those PostgreSQL tests persisted normal and reentrant domain data, executed the bound read-only Core order query through `CoreRepository`, checked the serialized contract, and exercised the missing-order negative path. Exact comparison confirms `services/manufacturing-core/**` is unchanged through `aec76ac036412bcd2062616ddcbcae5248bc514f`. The source run record retains the setup-attempt history and disposable database cleanup.

The current-main T1 integration job was skipped by scope. This evidence reuses only the still-identical Core source/test tree and does not claim a real BFF-to-Core HTTP exchange or broader integrated scenario.

## Acceptance boundary

DOD-WP-05 remains PENDING: CHG-035 leaves route/header/wire transport unspecified, WP-UI-001 still owns the BFF adapter, and WP-EVT-002 owns cross-service propagation. No F0 E2E-01/AV-SCEN-01 integrated acceptance, Keycloak identity propagation, factory observation or production behavior is claimed. See `evidence/WP-CORE-001/ACCEPTANCE-ASSESSMENT-AEC76AC-2026-12-08.md`.

Existing REAL test run: `evidence/WP-CORE-001/RUN-CORE-001-CURRENT-MAIN-E8CE429-20261208.json`.
