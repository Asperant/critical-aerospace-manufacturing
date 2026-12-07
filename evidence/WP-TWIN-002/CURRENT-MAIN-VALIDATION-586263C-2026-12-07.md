# WP-TWIN-002 exact-main validation — `586263C`

Current source: `586263c9c4bd91363cf7105b904fb900c35c4735`. This evidence refresh changes trace/run/bundle references only; WP-TWIN-002 product behavior and acceptance semantics are unchanged.

## Exact-current-main CI

| Workflow | Run | Result |
|---|---:|---|
| ci | 47887880198 | success |
| projectctl-full-regression | 47887880187 | success |
| release | 47887880328 | success |

The exact-main CI `t1-unit` job passed “Twin local projection tests and typing.” Its `t1-integration` job was skipped; no `586263C` integration execution is claimed.

## Supporting real integration evidence

The successful exact-main integration run at `ccd5096e290cd5bc30b076691c51d45ed5552ba7` (run 47872083512, job 146814076878) passed:

- REAL integration smoke;
- Core outbox to durable Twin projection over PostgreSQL and NATS JetStream;
- Twin durable PostgreSQL projection persistence;
- Core/Twin stale-state browser acceptance for WP-TWIN-002 / NFR-UX-002.

The actual broker interruption/backlog recovery test passed at exact main `02594bda79ba2714f5729ecaddfe08821e520336` (run 47843208200, integration job 146712111466). Its test file and the broker recovery implementation remain unchanged at `586263C`. The Core outbox integration test was subsequently revised and passed again at ccd5096. All relevant Twin behavior, broker recovery, Core outbox and browser acceptance paths are byte-identical from ccd5096 to `586263C`. CI changed-scope evidence at `586263C` does not claim that integration ran there.

## Acceptance boundary

These results record scoped persistence, interruption/recovery and stale-state presentation. They do not establish the five-minute outage / at-most-15-minute drain target in AV-SCEN-07, AV-SCEN-01/09, BENCH-PERF-CORE, EV-L4/final evaluation or DEP-035 milestone readiness. Requirement evidence remains pending where broader acceptance is still open. Generated payloads are not factory observations.
