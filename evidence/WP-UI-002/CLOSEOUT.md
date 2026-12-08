# WP-UI-002 — manufacturing facility state and operational views

Baseline: `origin/main` `bd14cfc64976677b0b14c540b2aad466bcf9b214`.
Corrective PR: [#372](https://github.com/Asperant/critical-aerospace-manufacturing/pull/372),
merged at `bd14cfc64976677b0b14c540b2aad466bcf9b214` from source head
`b06944c3e6c4c81875b3bc24bffcba360281b7cf`.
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

`projectctl check-done WP-UI-002` returns `UNKNOWN` because the selected DoD and
post-merge evidence are incomplete. Exact-main CI, projectctl full regression,
release, trace validation and drift checks passed after PR #372; the integration
job was skipped by changed-path scope. The exact run IDs and remaining blockers
are recorded in `POST-MERGE-CHECKPOINT-BD14CFC-2026-12-08.md`. No browser
integration, AV-SCEN-01 or accepted latency result is claimed.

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
  route-position facts, and the reader's required top-level equipment
  maintenance state. The corrected reader returns unavailable for such partial
  rows until those facts are supplied through an approved canonical
  producer/contract path. This is an explicit integration limitation, not a
  successful facility-state acceptance.
- Canonical DoD applicability conflicts on whether DOD-WP-08's S2 measurement
  requirement applies to this WP: the WP card omits it while the DoD definition
  includes S2 NFR-driven work. The p95 result remains unmeasured pending
  canonical resolution.
- Synthetic fixtures are used only for deterministic local contract and browser
  tests. They are not real-factory data and do not certify final acceptance.

No requirement, dependency, architecture authority or readiness node was
silently redefined.
