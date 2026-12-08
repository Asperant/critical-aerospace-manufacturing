# WP-TWIN-002 current-main validation — a608d01

- Exact current main: `a608d01f07c6c9aeb1497192a68467afb1769a84`.
- Required CI: `ci` 48027573813, `projectctl-full-regression` 48027573430, and `release` 48027573974 all succeeded on this exact SHA.
- Focused current-main Twin tests: `t1-unit`, job 147343996238, 27 passed and 9 deselected; Pyright reported zero errors, warnings or informations.
- Current-main `t1-integration` was skipped by the changed-scope gate. Last real integration/browser acceptance remains workflow 48018765665, job 147314374109, at `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`: five smoke tests, two Core outbox-to-Twin tests, eight PostgreSQL projection tests and authenticated stale-state browser acceptance passed with PostgreSQL 18/NATS JetStream.
- The scoped Twin service, integration-test and browser-test paths are byte-identical from ff736d0 through a608d01; no a608d01 integration execution is claimed.
- Trace validation: TL-01..12 PASS with zero findings; strict drift PASS.
- Selected DoD only. AV-SCEN-07 outage/drain timing targets, AV-SCEN-01/09, BENCH-PERF-CORE, broader EV-L4/final evaluation and DEP-035 remain open. No factory or certification claim.
