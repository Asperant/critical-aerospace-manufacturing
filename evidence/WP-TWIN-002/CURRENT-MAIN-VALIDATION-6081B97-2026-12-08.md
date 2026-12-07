# WP-TWIN-002 exact-main validation — `6081B97`

Current source: `6081b979007a1842cf32f5217d95917722b98ffe`. This evidence refresh changes evidence and trace references only; WP-TWIN-002 product behavior and acceptance semantics are unchanged.

## Exact-current-main CI

| Workflow | Run | Result |
|---|---:|---|
| ci | 47928555358 | success |
| projectctl-full-regression | 47928555533 | success |
| release | 47928555519 | success |

The exact-main CI `t1-unit` job passed the Twin local projection tests and typing. Its `t1-integration` job was skipped because the main delta was documentation/evidence only; no `6081B97` integration execution is claimed.

## Supporting real integration acceptance

The successful exact-main integration run at `464cd1310510166041610073fe321863b3a20e9d` (run 47920016519, job 146980270569) passed:

- REAL integration smoke;
- Core outbox to durable Twin projection over PostgreSQL and NATS JetStream;
- Twin durable PostgreSQL projection persistence;
- Core/Twin stale-state browser acceptance for WP-TWIN-002 / NFR-UX-002.

The actual broker interruption/backlog recovery test passed at exact main `02594bda79ba2714f5729ecaddfe08821e520336` (run 47843208200, job 146712111466). Its test file and the broker recovery implementation remain unchanged at `6081B97`. The WP-TWIN-002 implementation, acceptance test, Core outbox test, broker recovery test and browser test paths are unchanged between `464cd13` and `6081B97`.

## Acceptance boundary

These results record scoped persistence, interruption/recovery and stale-state presentation. They do not establish the five-minute outage / at-most-15-minute drain target in AV-SCEN-07, AV-SCEN-01/09, BENCH-PERF-CORE, EV-L4/final evaluation or DEP-035 milestone readiness. Requirement evidence remains pending where broader acceptance is still open. Generated payloads are not factory observations.
