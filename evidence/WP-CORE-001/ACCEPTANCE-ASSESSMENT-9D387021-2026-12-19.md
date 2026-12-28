# WP-CORE-001 selected current-main technical DoD assessment — 9d387021

Implementation PR #264 merged at `a5d1919efa1fc07baa9abee48e87ed9852f48d76`. This refresh binds WP-owned evidence to exact main `9d38702132edc2aaf277d6aff3f38f4290394c9a`. It changes no requirement semantics and does not claim complete WP acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Core domain, query contract, migrations, fixtures and typed context boundary are present on exact main. `repo:services/manufacturing-core/src/manufacturing_core/domain.py` `repo:services/manufacturing-core/src/manufacturing_core/query_v1.py` `repo:services/manufacturing-core/src/manufacturing_core/http_context.py` |
| DOD-WP-02 | PASS | Exact-main trace validation passes TL-01..12 with no findings; strict drift reports none. FR-CORE-001/002/013 evidence states remain pending. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Exact-main `ci`, `projectctl-full-regression` and `release` runs 50531366611, 50531366503 and 50531366591 succeeded at `9d38702132edc2aaf277d6aff3f38f4290394c9a`. |
| DOD-WP-05 | PENDING | No real BFF-to-Core HTTP exchange or no-fixture F0 E2E/AV scenario proves promised-consumer usability. CHG-035 defines no HTTP route, wire schema or service-auth mapping; no transport details are inferred. `repo:09_change/CHG-035.yaml` `repo:evidence/WP-CORE-001/FINAL-ACCEPTANCE-GAPS.md` |
| DOD-WP-06 | PASS | Core structured observability and health surfaces remain present. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | CI used disposable generated fixtures and test services. No factory, production or research-performance result is claimed. `repo:evidence/WP-CORE-001/RUN-CORE-001-CURRENT-MAIN-9D387021-20261219.json` |

## Exact acceptance gap

The remaining owner-executable implementation is complete. DOD-WP-05 awaits a canonical BFF-to-Core transport/auth binding under CHG-035 and subsequent real integration acceptance. WP-UI-001 and WP-EVT-002 cannot invent that route. FR-CORE-001/002/013 remain `EVIDENCE_PENDING`; no DONE claim is made.
