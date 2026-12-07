# WP-TWIN-001 exact-main validation — `f8d0b6a`

Current source: `f8d0b6a364b327c01d06e86c82c8adb584447fdc`.

Requirement impact: NONE. This evidence refresh changes only run/bundle
references and generated trace views; requirement behavior and acceptance
semantics are unchanged.

All three required post-merge workflows succeeded on that exact main revision:

| Workflow | Run | Result |
|---|---:|---|
| ci | 47877290115 | success |
| projectctl-full-regression | 47877290072 | success |
| release | 47877289940 | success |

The `ci` run's `t1-unit` job passed “Twin local projection tests and typing.”
Its `t1-integration` job was skipped, so no f8d0b6a integration execution is
claimed. The real PostgreSQL + NATS JetStream Core outbox → durable Twin
projection and Twin PostgreSQL persistence steps passed in exact-main run
47872083512 at `ccd5096e290cd5bc30b076691c51d45ed5552ba7`. The required Twin/Core
implementation, contract and integration-test paths are unchanged from ccd5096
to f8d0b6a, so that result is reused with its source binding retained.

Formal AV-SCEN-01/E2E-01 and EV-L5 evaluation remain pending; no live factory
data, deployed identity acceptance or overall readiness is claimed.
