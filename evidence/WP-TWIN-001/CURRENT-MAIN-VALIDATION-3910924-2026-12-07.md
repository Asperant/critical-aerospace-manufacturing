# WP-TWIN-001 exact-main validation — `3910924`

Current source: `39109242dcea1bbcc5d7f70522140bf1a4a31e81`.

All three required post-merge workflows succeeded on that exact main revision:

| Workflow | Run | Result |
|---|---:|---|
| ci | 47882463602 | success |
| projectctl-full-regression | 47882463563 | success |
| release | 47882463623 | success |

The `ci` run's `t1-unit` job passed “Twin local projection tests and typing.”
Its `t1-integration` job was skipped, so no 3910924 integration execution is
claimed. The real PostgreSQL + NATS JetStream Core outbox → durable Twin
projection step passed in exact-main run 47872083512 at `ccd5096`. All relevant
Twin/Core implementation, contract and integration-test paths are unchanged
from ccd5096 to 3910924, so that result is reused with its original source
binding retained.

Formal AV-SCEN-01/E2E-01 and EV-L5 evaluation remain pending; no live factory
data, deployed identity acceptance or overall readiness is claimed.
