# WP-CORE-001 current-main technical acceptance assessment — 2026-12-08

Prepared by the implementation agent under the authorized Asrın campaign. This records verified evidence and the exact remaining acceptance gap; it is not a human owner attestation or lifecycle transition.

Implementation PR #264 merged as `a5d1919efa1fc07baa9abee48e87ed9852f48d76`. Exact current main is `aec76ac036412bcd2062616ddcbcae5248bc514f`. The previously executed Core source/test/contract acceptance was at `e8ce42972ba54dfa7731f81b25b55adf396ef9da`; exact comparison confirms `services/manufacturing-core/**` has no changes through current main `aec76ac036412bcd2062616ddcbcae5248bc514f`.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Canonical domain, query contract, migrations, fixtures, internal context binder and tests exist. `repo:services/manufacturing-core/src/manufacturing_core/domain.py` `repo:services/manufacturing-core/src/manufacturing_core/query_v1.py` `repo:services/manufacturing-core/src/manufacturing_core/http_context.py` `pr:264` |
| DOD-WP-02 | PASS | Current-main trace validation is PASS and requirement evidence remains honestly pending where broader integrated acceptance is outstanding. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Exact-main `ci`, `projectctl-full-regression` and `release` runs 47984978259, 47984978232 and 47984978247 succeeded at `aec76ac036412bcd2062616ddcbcae5248bc514f`. |
| DOD-WP-05 | PENDING | No real BFF-to-Core HTTP exchange or no-fixture F0 E2E/AV scenario proves promised-consumer usability. WP-UI-001 owns the future BFF adapter; WP-EVT-002 owns shared integration. CHG-035 defines no HTTP route, headers or wire payload, so this WP adds none. `repo:docs/04_Work_Breakdown_Structure.md` `repo:project_control/merged_external_bindings.yaml` |
| DOD-WP-06 | PASS | Core retains correlation-aware structured observability and its health surface. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | The PostgreSQL acceptance used synthetic development fixtures, which are not represented as factory, final research or production evidence. `repo:evidence/WP-CORE-001/RUN-CORE-001-CURRENT-MAIN-E8CE429-20261208.json` |

## Verified Core boundary

The existing internal boundary binds exact operation `core.order-query`, version 1, to the `core.order-query.v1` contract; validates exact `WorldID` equality against already server-derived context; retains correlation, causation, trace and explicit UTC versus simulation-time semantics; and invokes the actual read-only Core query. It carries no actor, role or permission fields. CHG-035 explicitly allocates this internal producer artifact without adding a route, header, wire schema or protected-action authorization.

## Real Core query acceptance reused

At source main `e8ce42972ba54dfa7731f81b25b55adf396ef9da`, 48 focused context/query contract tests passed and 3 disposable PostgreSQL 18.6 tests passed, including normal and reentrant persisted reads through the context binder and the missing-order negative path. The exact-main current `ci` run also passed T1 unit/static/contract checks; its T1 integration job was skipped by scope. The historical test run preserves its setup-attempt history and cleanup record.

## Exact remaining work

DOD-WP-05 remains pending until the separately owned WP-UI-001 BFF adapter and WP-EVT-002 integration provide a real cross-service/F0 acceptance path. This assessment makes no BFF exchange, Keycloak identity propagation, integrated manufacturing scenario, factory or production-performance claim. No implementation in another WP is substituted here.
