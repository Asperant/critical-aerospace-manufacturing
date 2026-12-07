# WP-TWIN-001 exact-main validation — `ccd5096`

Source: `ccd5096e290cd5bc30b076691c51d45ed5552ba7`.

All three required post-merge workflows succeeded on that exact main revision:

| Workflow | Run | Result |
|---|---:|---|
| ci | 47872083512 | success |
| projectctl-full-regression | 47872083441 | success |
| release | 47872083752 | success |

The `ci` run's `t1-unit` job passed “Twin local projection tests and typing.”
Its `t1-integration` job passed both “Core outbox to durable Twin projection
(real PostgreSQL and JetStream)” and “Twin durable projection persistence
(real PostgreSQL, WP-TWIN-001).” The real integration test also exercises a
validly enveloped delivery scoped to a different world and verifies it is
rejected without changing the processed-message ledger or projection.

This binds local DoD evidence for the selected Twin projection boundary. Formal
AV-SCEN-01/E2E-01 and EV-L5 evaluation remain pending; no live factory data,
deployed identity acceptance or overall readiness is claimed.
