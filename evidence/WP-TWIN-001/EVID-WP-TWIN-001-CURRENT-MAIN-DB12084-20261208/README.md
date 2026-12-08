# WP-TWIN-001 current-main evidence bundle — db12084

This bundle binds WP-TWIN-001 selected DoD evidence to exact main `db12084c8ae15995b246ca09dc12c19aa6b7c3b8` and technical closure PR #333 / `6925609448e5e153d65115a1dd3d1eab448f6348`.

GitHub Actions `ci`, `projectctl-full-regression` and `release` all passed at that SHA. The REAL `t1-integration` job passed the two Core outbox-to-Twin tests, six Twin PostgreSQL projection tests, and the five-test integration smoke. The Twin local projection test step passed 27 tests and Pyright reported zero findings. Trace validation and strict drift passed.

The evidence covers the selected WP-TWIN-001 DoD and the bounded real integration path. EV-L5, formal AV-SCEN-01/E2E-01, deployed service-identity acceptance and broader readiness remain open. The run uses disposable infrastructure, not factory data.

PR impact declaration: this evidence-only change declares FR-TWIN-001, FR-TWIN-002, and FR-TWIN-009 in the canonical TL-13 Requirements field.
