# WP-CORE-004 selected DoD assessment — current main 2b6d638 — 2026-12-08

Implementation PR #178 merged as `d2753de2d6f142fca822c055a6ff6d3a809a40bf`. Exact current main is `d7a0b9b1c5de2e25d1858956271438467c588177`. The focused source and test paths for rework history, lineage and genealogy queries are unchanged from the existing REAL run at `3b963221a85c652cb5f34100b35e4e54fb07b9b7` through this main revision.

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | Append-only route/rework history, split/merge lineage, persistence and query deliverables exist. Protected `ExecuteApprovedReworkDirective` does not: the authoritative approval lookup, lifecycle transition interface and frozen protected-command binding are absent. The canonical trace explicitly records this gap. `repo:services/manufacturing-core/src/manufacturing_core/rework_repository.py` `repo:docs/03_Requirements_Traceability_Matrix.md` |
| DOD-WP-02 | PASS | Exact-main trace validation and strict drift pass at `d7a0b9b1c5de2e25d1858956271438467c588177`; all four requirements remain `EVIDENCE_PENDING`. `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | Exact-main `ci`, `projectctl-full-regression`, and `release` runs 47990712032, 47990712190, and 47990712292 succeeded at `d7a0b9b1c5de2e25d1858956271438467c588177`. |
| DOD-WP-04 | PENDING | The existing REAL disposable PostgreSQL run passed 138 focused tests at `3b963221`; those WP-CORE-004 source/test files are unchanged through `d7a0b9b1c5de2e25d1858956271438467c588177`. Protected rework-command authorization negatives cannot be exercised until the canonical command and approval binding exist. `repo:evidence/WP-CORE-004/RUN-CORE-004-CURRENT-MAIN-3B96322-20261208.json` |
| DOD-WP-06 | PASS | Genealogy queries emit structured operation/outcome/duration records with correlation IDs, and Core health checks runtime database access. `repo:services/manufacturing-core/src/manufacturing_core/genealogy_queries.py` `repo:services/manufacturing-core/src/manufacturing_core/observability.py` |
| DOD-WP-07 | PASS | Core documentation records relational genealogy, rework-history behavior, query boundaries and limitations. `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | Fixtures and scale inputs are synthetic engineering evidence; no factory observation, final aerospace performance result or certification is claimed. `repo:evidence/WP-CORE-004/CURRENT-MAIN-VERIFICATION-D7A0B9B-2026-12-08.md` |

## Exact remaining boundary

The current canonical records state that protected rework execution needs an authoritative approved-directive lookup, a lifecycle transition producer interface, and a frozen protected-command contract binding target, actor, WorldID, proposal/version, state revision, expiry, policy and idempotency. `ExecuteApprovedReworkDirective` is still listed as a candidate command; the project scope says command names do not define payloads or authorization semantics. Implementing execution now would invent protected-action semantics. This WP remains incomplete at DOD-WP-01 and DOD-WP-04. DEP-029 remains a HARD `INTEGRATION@COMPONENT_READY` edge at its declared later-stage gate.

No protected command, architecture, canonical schema, trace coverage state or product behavior was changed by this evidence refresh.
