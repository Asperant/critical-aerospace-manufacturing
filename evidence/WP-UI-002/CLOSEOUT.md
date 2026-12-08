# WP-UI-002 — manufacturing facility state and operational views

Baseline: `origin/main` `85903fb95ed9180bba4ff969529fefb8890c22ff`.
Branch: `wp/WP-UI-002-projection-fidelity`.
Requirements: `FR-UI-002`, `NFR-PERF-005`.
Corrective implementation commit: `21252ac35154e48a77ee0f8c478de70c01e3593f`.
Owner-local implementation status: scoped query correction implemented; full
facility-state runtime acceptance remains incomplete because current Twin
projections do not contain all facts required by the response contract.
Final DONE status: not claimed.

## Implemented

- Added the closed `bff.facility-state.v1` response contract and synthetic
  fixture under `services/operations-bff/contracts/v1/`.
- Added the BFF's read-only Twin facility-state port and query service. The
  demo reader binds each facility and overview query to the requested world and
  branch, and rejects an actor/world mismatch. The current projection supports
  world and branch only; simulation-run and historical `as_of` requests return
  unavailable instead of silently reading the current projection.
- Projection revision and entity rows are read in one read-only repeatable-read
  transaction, so returned data and its revision timestamp come from the same
  database snapshot.
- Kept lot `lifecycle_state`, `execution_state` and `hold_state` independent;
  route visit identity and position remain explicit. No browser or BFF route
  mutates canonical manufacturing state.
- Removed demo defaults for lot lifecycle, execution, hold and route fields.
  Missing lot or equipment facts now produce an unavailable Twin response;
  the BFF does not fabricate a complete facility view from partial projection
  rows. Projection revision timestamps supply `as_of`.
- Added `GET /v1/facility-state` with no partial/empty success on an unavailable
  or invalid Twin snapshot. Existing BFF access logging, correlation headers,
  authentication and cache-control apply to the route.
- Added the Command Center facility view with equipment and lot tables, honest
  freshness display, URL-backed world selection, and bounded three-second
  polling through the BFF only. The browser holds no broker, database or
  identity-provider client.
- Updated generated frontend contract types and boundary checks.

## Trace and verification

| Requirement / verification | Evidence |
|---|---|
| FR-UI-002 | `facility-state.v1`, `FacilityStateService`, `OverviewPage` facility view, world-scoped client and browser tests |
| Facility/overview reader scope | `tools/demo-runtime/tests/test_twin_reader_scope.py`: query binds requested world/branch, actor mismatch and unsupported scope fail closed, and incomplete lot facts are not synthesized |
| NFR-PERF-005 | Bounded polling implementation and a focused cadence test; final accepted LAN/integration p95 measurement remains pending |
| TEST-UI-BROWSER | 94 frontend tests, including facility rendering, malformed/unavailable responses, world binding and polling cadence |
| Contract validation | BFF contract/transport tests validate the new schema, fixture, OpenAPI path and negative paths |

On corrective commit `21252ac`, the demo-runtime and Operations BFF suites passed
254 tests. Ruff check/format, Pyright for the changed regression test, and
`ci/scripts/check_test_strategy.py` passed; the
strategy covered 224 test files in 82 suites with no violations. The test run
reported one existing Starlette/httpx TestClient deprecation warning. The
frontend test results above are from the earlier implementation and were not
rerun for this backend-only correction.

`projectctl check-done WP-UI-002` returns `UNKNOWN` because post-merge evidence
is not yet available. No merge, browser integration, AV-SCEN-01, or accepted
latency result is claimed by this branch.

## Readiness and acceptance boundary

- `projectctl startability WP-UI-002` on the current baseline is `STARTABLE`.
- `DEP-105` is `READY` for the previously published session/overview contract
  slice. The additive facility-state path is covered by this WP's contract
  tests; readiness evidence for the changed OpenAPI blob must be refreshed at
  the merged current-main revision before a later readiness/merge gate.
- `DEP-106` is `NOT_READY` at `MILESTONE_EXIT` and is not a START blocker. Real
  Twin integration, real Keycloak, cross-service acceptance, AV-SCEN-01,
  DEMO-GS01-001 and the accepted-profile `BENCH-PERF-UI` run remain external or
  later-stage evidence gates.
- Current event-backed Twin projections lack lot lifecycle/execution/hold and
  route-position facts, and equipment maintenance state. With the strict
  response mapping, the current demo projection is therefore reported as
  unavailable until those facts are supplied through an approved canonical
  producer/contract path. This is an explicit integration limitation, not a
  successful facility-state acceptance.
- Synthetic fixtures are used only for deterministic local contract and browser
  tests. They are not real-factory data and do not certify final acceptance.

No requirement, dependency, architecture authority or readiness node was
silently redefined.
