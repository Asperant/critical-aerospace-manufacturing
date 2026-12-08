# WP-TWIN-002 current-main validation — 712A605

Exact current main: `712a60582b0ef6acef4c7303d5034dfc0c800554`. Technical closure remains PR #295 / `501b424605a37ddc20765484c54c9045e8a030b1`. This evidence-only refresh updates the run, bundle and WP-owned trace references; product behavior and requirement evidence states are unchanged.

## Current-main CI

| Workflow | Run | Result |
|---|---:|---|
| ci | 48021478882 | success; `ci-gate` passed |
| projectctl-full-regression | 48021478672 | success |
| release | 48021478676 | success |

The exact-main CI `t1-integration` job was skipped by its changed-scope gate because the 712a605 main change contains evidence, RTM and trace artifacts only. Exact-main `t1-unit` passed the shared Twin projection suite (27 passed, 9 deselected); Pyright reported zero errors, warnings or informations. The last REAL PostgreSQL/NATS/browser integration run is at `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`: 5 smoke tests, 2 Core outbox-to-Twin tests, 8 Twin PostgreSQL projection tests and the authenticated stale-state browser acceptance passed. A direct Git comparison confirms Twin implementation, integration test and browser test paths are byte-identical between `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a` and `712a60582b0ef6acef4c7303d5034dfc0c800554`. The record does not claim that integration ran at `712a60582b0ef6acef4c7303d5034dfc0c800554`.

Trace registry validation and strict drift passed after updating only WP-owned evidence bindings; requirement evidence states remain unchanged. `projectctl check-done WP-TWIN-002` was evaluated against this refreshed evidence.

## Acceptance boundary

AV-SCEN-07 five-minute outage / 15-minute drain targets, AV-SCEN-01/09, BENCH-PERF-CORE, broader EV-L4/final evaluation and DEP-035 remain open. Generated test payloads are not factory observations. No Plane lifecycle or final project readiness claim is made.
