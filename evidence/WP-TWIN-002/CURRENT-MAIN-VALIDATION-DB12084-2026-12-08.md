# WP-TWIN-002 exact-main validation — db12084

Current source: `db12084c8ae15995b246ca09dc12c19aa6b7c3b8`. Technical closure remains PR #295 / `501b424605a37ddc20765484c54c9045e8a030b1`. This evidence refresh changes only current-main evidence and the four WP-owned trace bindings; it does not change product behavior or promote requirement evidence states.

## Exact-current-main CI

| Workflow | Run | Result |
|---|---:|---|
| ci | 48012406131 | success |
| projectctl-full-regression | 48012405885 | success |
| release | 48012405761 | success |

The REAL `t1-integration` job 147293340352 passed on this exact SHA: 5 integration smoke tests (including broker recovery), 2 Core outbox-to-Twin tests, 6 PostgreSQL 18 Twin projection tests, and the WP-TWIN-002 authenticated stale-state browser acceptance. The `t1-unit` job 147293254098 passed the shared Twin local projection suite (27 passed, 7 deselected) and Pyright (zero findings).

`cap_trace validate --json` passed with 12 checks and zero findings. `cap_trace drift --strict` passed with no drift. Requirement states remain `EVIDENCE_PENDING` where broader acceptance has not been completed.

## Acceptance boundary

This records bounded real PostgreSQL/NATS recovery and stale-state UI evidence. It does not measure AV-SCEN-07's five-minute interruption / at-most-15-minute drain target, AV-SCEN-01/09, BENCH-PERF-CORE or broader EV-L4/final evaluation. `DEP-035` remains at its existing later-stage gate. Generated data is not factory data.

Host-local attempts are recorded separately and are not counted as passes: `evidence/WP-TWIN-002/LOCAL-VERIFICATION-ATTEMPTS-2026-12-08.md`.
