# WP-CORE-007 current-main acceptance checkpoint — 2026-12-08

Baseline: `main` at `ff9f4815b2e6fe8f20f5935d8e15759220801bf7`.
Technical closure: PR [#262](https://github.com/Asperant/critical-aerospace-manufacturing/pull/262),
merged at `3888eeaabcf476afbbf641b4550a64752e104845` from
`3534a42670cde25c7c86300ca5d7783130d270a9`.
Owner: Asrın Dündar. Requirements: `FR-CORE-013`, `NFR-DEP-004`.

## Current-main verification

- A dedicated PostgreSQL 18.6 disposable container was bound to loopback only,
  used no shared volume, and was removed after the run.
- The role-matrix, Core persistence and role-contract suites passed: **31 passed
  in 4.90s**. Four schema runtime roles allowed only same-schema SELECT/INSERT;
  UPDATE and cross-schema SELECT/INSERT were denied. Core persistence tests
  covered migration creation, replay, checksum validation and migration/runtime
  role separation.
- Exact-main GitHub `ci` run `48054136884`,
  `projectctl-full-regression` run `48054136832`, and `release` run `48054136796`
  passed on `ff9f4815b2e6fe8f20f5935d8e15759220801bf7`.
- `cap_trace validate --base ff9f4815b2e6fe8f20f5935d8e15759220801bf7` and
  `cap_trace validate --json` passed with zero findings after the trace update;
  `cap_trace drift --strict` reported no drift. The current run and bundle are
  linked while both requirement evidence states remain `EVIDENCE_PENDING`.

## Selected WP DoD assessment

| Criterion | Result | Basis |
|---|---|---|
| DOD-WP-01 | PASS | Versioned Core migration runner, status ledger and four-schema role matrix exist at the declared paths. |
| DOD-WP-02 | PASS | This PR binds the current role-matrix run and bundle to FR-CORE-013 and records the Core run as supporting NFR-DEP-004 evidence. Both requirement evidence states remain pending. |
| DOD-WP-03 | PASS | Exact-main CI, projectctl-full-regression and release workflows passed; no retry or quarantine is used for this focused acceptance. |
| DOD-WP-04 | PASS | Real PostgreSQL denies same-schema UPDATE and foreign-schema access; persistence tests exercise migration replay and checksum rejection. |
| DOD-WP-06 | PASS | Existing Core observability and migration status surfaces remain documented in `services/manufacturing-core/README.md`. |
| DOD-WP-07 | PASS | Operator migration and role guidance exists in the Core README; ADR-0002 records the PostgreSQL store decision. |
| DOD-WP-12 | PASS | The test used disposable PostgreSQL and generated test identities only; it makes no factory or deployed-identity claim. |

The real PostgreSQL result supports the Core migration and restricted-role
slice. It does not establish deployed Core, Twin, Automation or AI identities,
shared-host DEP-007 readiness, or full `TEST-SEC-SVCID` acceptance.

## Remaining acceptance and disposition

- `DEP-007` remains a HARD integration-stage dependency owned by Yavuz. Its
  shared-host integration acceptance is not available in this WP's current
  evidence.
- `NFR-DEP-004` is A1 and owned by Yavuz. The release-deployment measurement
  remains `observed: null`; this Core run is supporting evidence, not a PASS for
  the release-level requirement.
- The WP card omits `DOD-WP-08`, while `docs/08` applies it to NFR-driven A1
  work. That canonical applicability conflict is unresolved. No measurement or
  interpretation is invented.

Do not mark WP-CORE-007 DONE from this checkpoint. The exact WP-local evidence
is preserved for the approved lifecycle evaluator; external integration and
the DOD applicability conflict remain visible.
