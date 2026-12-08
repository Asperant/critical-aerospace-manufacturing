# WP-TWIN-001 current-main validation — 2026-12-08

Owner: Asrın Dündar. Exact source main: `db12084c8ae15995b246ca09dc12c19aa6b7c3b8`. Technical closure: PR #333 at `6925609448e5e153d65115a1dd3d1eab448f6348`.

## Exact-main verification

- GitHub Actions `ci` run [48012406131](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/48012406131) succeeded on exact `db12084`. Its Twin local projection step passed **27 tests**, with **7 integration tests deselected**; Pyright reported zero errors, warnings, or informations.
- The same `ci` run's REAL `t1-integration` job 147293340352 passed. The Core outbox → JetStream → durable Twin integration step passed **2 tests**; Twin PostgreSQL projection persistence passed **6 tests**; the integration smoke, including the Twin broker-recovery test, passed **5 tests**.
- `projectctl-full-regression` run [48012405885](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/48012405885) and `release` run [48012405761](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/48012405761) succeeded on the same exact main SHA.
- `cap_trace validate --json`: PASS, TL-01 through TL-12, zero findings. `cap_trace drift --strict`: PASS, no RTM drift. Repository `projectctl validate --json`: PASS.

The `t1-integration` run exercised disposable PostgreSQL 18 and NATS JetStream. It verified the current source after WP-TWIN-006's additive `PostgresProjectionStore` query was merged. No factory data or production deployment was used.

## Acceptance boundary

Selected WP-TWIN-001 DoD is supported by exact-main tests and the real Core outbox → durable Twin projection path. FR-TWIN-001 evidence remains pending for EV-L5. Formal AV-SCEN-01/E2E-01, deployed service identity acceptance, broader event scenarios, and the wider DN-EVT-SPINE / DN-RT-PG gates remain open. No factory or overall readiness claim is made.
