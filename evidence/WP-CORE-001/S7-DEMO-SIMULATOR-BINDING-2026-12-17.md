# S7 Demo Runtime Simulator binding slice

- Work package: `WP-CORE-001`
- Source main at integration: `4996ebde096f6c5ff841a15d7ab93e1ccabd56db`
- Change: both Demo Runtime `OperationalFacility` construction paths now bind a unique `simulation_run_id` and explicit `branch_id=PRIMARY`. The standard simulation response carries the binding into its initial and final state views. The quality-excursion event reference includes the run identity so identical seeded invocations cannot collide.
- Scope limit: these run bindings do not establish a Core-to-Simulator identity or revision correspondence. The facility snapshot query still returns incomplete state when that correspondence or physical source facts are absent. No fixture or fabricated Core revision was added.

## Verification

- Focused Core facility contract/query/auth-route, Simulator physical-view, and Demo Runtime binding tests: 32 passed.
- Test-strategy validation: passed (260 test files, 107 suites).
- Contract schema and instance validation: passed (46 schemas, 12 instances).
- `projectctl validate`: passed with existing documentation warnings.
- `projectctl startability WP-CORE-001`: `STARTABLE`.
- Strict trace validation and drift check: passed.

The real PostgreSQL/NATS/Keycloak/Core/Simulator/Twin/BFF/browser chain was not accepted by this slice. Current Demo Runtime preflight still reports its external Tailscale UI/Keycloak redirect check unavailable; the complete facility-state acceptance remains outstanding.
