# WP-TWIN-001 exact-main validation — `a401768`

Current source: `a4017685f1b392efb154980b328a674697ab5cdf`.

All three required post-merge workflows succeeded on that exact main revision:

| Workflow | Run | Result |
|---|---:|---|
| ci | 47884908269 | success |
| projectctl-full-regression | 47884908235 | success |
| release | 47884908259 | success |

The `ci` run's `t1-unit` job passed “Twin local projection tests and typing.”
Its `t1-integration` job was skipped, so no a401768 integration execution is
claimed. The real PostgreSQL + NATS JetStream Core outbox → durable Twin
projection step passed in exact-main run 47872083512 at `ccd5096`. All relevant
Twin/Core implementation, contract and integration-test paths are unchanged
from ccd5096 to a401768, so that result is reused with its original source
binding retained.

Formal AV-SCEN-01/E2E-01 and EV-L5 evaluation remain pending; no live factory
data, deployed identity acceptance or overall readiness is claimed.
