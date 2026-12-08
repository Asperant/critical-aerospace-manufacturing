# WP-TWIN-002 current-main validation — 17c8092

Validation source: `17c80925e64307cd01388e465fbbdc70df72248d`.
Technical closure remains PR #295, merged as
`501b424605a37ddc20765484c54c9045e8a030b1`.

## Exact-main workflow results

| Workflow | Run | Result |
|---|---:|---|
| `ci` | 47957228881 | PASS; `t1-unit`, `t1-static`, `t1-contract` and `ci-gate` succeeded; `t1-integration` was skipped by scope |
| `projectctl-full-regression` | 47957228738 | PASS |
| `release` | 47957228873 | PASS |

The exact-main CI run includes the Twin local projection suite in `t1-unit`.
Its integration job was skipped because the current-main changes did not touch
an integration path. No current-main integration pass is claimed for 17c8092.

## Existing REAL integration still applies to this source

The most recent relevant REAL integration passed at source main
`4f56e3202eb0f8614f7d09ac852b38df3ec1458f`, CI run 47931178957, job
147019791420. It covered PostgreSQL/NATS Twin persistence, Core outbox
projection, JetStream broker interruption/recovery and authenticated stale-state
browser acceptance. A scoped Git diff from 4f56e32 to 17c8092 found no changes
to Twin source, Twin tests, Core-to-Twin integration, broker-recovery tests, or
the browser acceptance spec.

## Trace checks

- `cap_trace validate --json`: PASS, zero findings.
- `cap_trace drift --strict`: PASS, no drift.

This is selected WP DoD evidence only. It does not claim AV-SCEN-07's full
five-minute outage/drain target, AV-SCEN-01/09, BENCH-PERF-CORE, final
evaluation, or DEP-035 milestone readiness. Requirement evidence stays at its
existing `EVIDENCE_PENDING` levels.
