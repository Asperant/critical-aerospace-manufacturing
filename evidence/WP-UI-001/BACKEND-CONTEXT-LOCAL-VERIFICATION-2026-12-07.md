# WP-UI-001 backend context binding — local verification

Initial remote-main revision: `44e6a25ed08543e06b9a73fab0609f36ad5971d4`.
Final rebased verification base: `c6e56c007733c40f068997b3624836e1ef5a5a3f`.

## Implemented in this slice

`operations_bff.backend_context` binds a structural `core.order-query.v1`
request to exact operation/version metadata, an explicit WorldID, a
session-derived `ActorContext`, correlation/causation/trace IDs, and an
explicit UTC or shared `SimulationTime` value. It rejects mismatched worlds,
operation/version, contract identity, non-session actors, and invalid time
context without echoing supplied values. The binding objects are immutable and
do not accept raw browser headers.

The BFF package now declares its direct dependency on the shared
`cap-contracts` package. The FR-UI-001 trace realization points to the existing
shell, BFF contract, and this implementation; its coverage remains `ALLOCATED`
and final evidence remains `EVIDENCE_PENDING`.

## Checks run

- Full Operations BFF suite: **243 passed** (4.05 s), one existing Starlette
  deprecation warning.
- Ruff check and format check: **passed**.
- Operations BFF Pyright: **0 errors, 0 warnings, 0 informations**.
- Contract validation: **31 schemas and 12 instances passed**.
- Trace validation: **PASS**; strict trace drift check: **PASS**.
- Final PR requirement-impact check: `mfgctl trace impact` returned **PASS**
  for `FR-UI-001` after the PR body was updated to include the exact
  `Requirements: FR-UI-001` field.

The pytest invocation used the locked `ci` environment without
`pytest_quarantine`: that plugin is not installed in the local environment.
No test was deselected by that invocation.

## Exact remaining boundary

This is an internal typed context binding, not a live BFF-to-Core HTTP client.
Current Core exposes `core.order-query.v1` as a Python query contract and an
internal context binder; there is no Core HTTP route or approved HTTP context
wire/header schema in the current canonical source. No service credential or
actor-to-Core authorization mapping is defined here. Therefore no HTTP
serialization, service authentication, real Core/Twin adapter, browser-to-live
backend acceptance, or NFR-PERF-014 measurement is claimed. These requirements
remain open for WP-UI-001 / WP-EVT-002 integration; no fixture is presented as
live acceptance.
