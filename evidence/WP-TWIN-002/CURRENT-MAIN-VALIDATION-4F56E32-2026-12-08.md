# WP-TWIN-002 exact-main validation — `4F56E32`

Current source: `4f56e3202eb0f8614f7d09ac852b38df3ec1458f`. This evidence refresh changes the owned trace and evidence references; it does not change WP-TWIN-002 product behavior or acceptance semantics.

## Exact-current-main CI

| Workflow | Run | Result |
|---|---:|---|
| ci | 47931178957 | success |
| projectctl-full-regression | 47931179285 | success |
| release | 47931178878 | success |

The exact-main `t1-unit` job passed Twin local projection tests and typing. The exact-main `t1-integration` job also passed in REAL mode, including Twin PostgreSQL persistence, Core outbox-to-Twin projection, JetStream broker recovery and Core/Twin stale-state browser acceptance.

## Acceptance boundary

This evidence records scoped persistence, interruption/recovery and stale-state presentation on exact main. It does not establish the five-minute outage / at-most-15-minute drain target in AV-SCEN-07, AV-SCEN-01/09, BENCH-PERF-CORE, EV-L4/final evaluation or DEP-035 milestone readiness. Requirement evidence remains pending where broader acceptance is still open. Generated payloads are not factory observations.
