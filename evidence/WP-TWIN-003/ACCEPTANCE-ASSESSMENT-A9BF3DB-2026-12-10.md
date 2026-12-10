# WP-TWIN-003 selected DoD assessment — main a9bf3db — 2026-12-10

Assessment is bound to current main `a9bf3db4e7eaa05e8cac7037c0d95ad00c5ae07c`.

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | The versioned query API, contract/fixtures, read-scope checks, and Scheduler adapter exist. Production Twin projection mapping for route position, eligibility, current revision, priorities/due dates, maintenance state, schedule version, and freshness, plus a production query transport, are not defined or implemented. No mapping or transport was invented. |
| DOD-WP-02 | PASS | `cap_trace validate --json` passed TL-01 through TL-12 with zero findings on this exact main; `cap_trace drift --strict` found no drift. |
| DOD-WP-03 | PASS | Exact-main CI `48551119957`, projectctl full regression `48551120261`, and release `48551120181` succeeded on `a9bf3db4e7eaa05e8cac7037c0d95ad00c5ae07c`. |
| DOD-WP-04 | PASS | Focused current-main tests passed: 28 Twin/Scheduler/contract tests and 66 Scheduler snapshot tests, including invalid shape, stale/freshness, world mismatch, and read-scope denial paths. |
| DOD-WP-06 | PENDING | Query-duration instrumentation exists. A production query transport with correlation-aware structured logs and an exposed health surface for this capability is not present, so runtime observability acceptance is incomplete. |
| DOD-WP-07 | PASS | The query contract, implementation boundary, and limitations are documented in `services/operational-twin` and `evidence/WP-TWIN-003`. |
| DOD-WP-12 | PASS | Unit fixtures are engineering evidence only; no real-factory or final research claim is made. |

The exact-main requirements remain FR-TWIN-008, NFR-PERF-001, and NFR-PERF-004.
NFR-PERF-001/004 measurements and AV-SCEN-01 integrated acceptance remain
`NOT_YET_EXECUTED`. The current contracts do not specify the production read
mapping or transport. WP-TWIN-003 is not complete; no DONE or lifecycle claim is
made.
