# WP-SEC-003 Core entrypoint negative verification

Run date: 2026-12-07  
Implementation revision: `b47c904e912f6e65cec8fd7fda04539b4a0cb15d`  
Test: `TEST-SEC-003-002` / `TEST-SEC-AUTHZ-NEG` Core-entrypoint subset

## Environment

- Disposable PostgreSQL 18 container from `postgres:18-alpine`
  (`sha256:898c60cb390d1085bc97bdd6a1ae968757421df394b071848b52b1c09c89d6a5`).
- The persistence fixture created a unique database and restricted migration/runtime
  roles, then dropped them after each pytest session.
- NATS was started by the shared integration-service script but was not used by
  these Core authorization checks.

## Results

- Focused Core authorization integration: 2 passed.
- Full Core PostgreSQL persistence suite: 120 passed.
- Core authz/enforcement unit suite: 163 passed.
- Test Strategy: PASS, 213 test files across 73 suites, no violations.
- Pyright for Manufacturing Core: 0 errors, 0 warnings, 0 informations.
- Ruff check and format: PASS.
- `projectctl validate`: PASS (documentation-only validation; live Plane state is
  not represented by this command).
- `cap_trace validate --json`: PASS, no findings.
- `cap_trace drift --strict`: PASS, no drift.
- Current-main `projectctl startability WP-SEC-003`: STARTABLE at base
  `20ea574cbcd104ad34f8808dcc8d4766b4c2a3a4`.

The real PostgreSQL checks call the existing `CoreTransitionService` hold and
release entrypoints. They verify authorization rejection leaves no command-ledger,
hold-state or outbox effect. The release case begins with a legitimately active
hold and verifies the denied release preserves it.

## Acceptance boundary

This run does not authenticate an actor or bind identity-provider claims. The
Core methods receive a permission collection from their caller; the canonical
role-to-permission matrix remains unresolved. No Automation service or policy
gate exists in this checkout. Therefore this is not full `TEST-SEC-AUTHZ-NEG`,
does not establish resistance to forged actor/role context at an HTTP boundary,
and does not claim AV-SCEN-04, BENCH-RQ3-001, DN-SEC-BASE readiness, WP DONE or a
lifecycle transition. Those integration/acceptance obligations remain pending.
