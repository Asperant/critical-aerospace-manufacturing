# WP-CORE-004 current-main verification — 2026-12-08

Owner: Asrın Dündar. Source main: `3b963221a85c652cb5f34100b35e4e54fb07b9b7`.
Implementation PR #178 merged as `d2753de2d6f142fca822c055a6ff6d3a809a40bf`.

## Real PostgreSQL execution

The focused rework, split/merge lineage, persistence and genealogy-query suite ran against a disposable PostgreSQL 18.6 Alpine container bound only to `127.0.0.1:55444`. The image digest was `sha256:9ba53c7d41ea093baf5c1ba635ba5434c4f979880527d49bb7d9237d3193085b`. The test used isolated databases and separate migration/runtime roles; no shared demo or Plane service was touched.

Result: **138 passed in 33.72 seconds**. The container was stopped and removed after the run.

The separate `test_wp_normal_query_sanity` passed in 12.91 seconds. It measured 30 ancestry queries over 1,000 terminal lots: median 2.479 ms, p95 3.864 ms, max 4.315 ms. It measured 30 equipment-exposure queries over 100 equipment identities: median 0.566 ms, p95 1.035 ms, max 1.173 ms. These are local synthetic-data sanity measurements, not final integrated performance claims.

## Canonical validation and exact-main CI

- `projectctl validate`: PASS (documentation-only validation; warnings remain visible).
- `cap_trace validate --json`: PASS, 12 checks and 0 findings.
- `cap_trace drift --strict`: PASS, no drift between `traceability/trace_edges.yaml` and docs/03 §17.
- `ci` run 47974279254: success on exact main SHA `3b963221a85c652cb5f34100b35e4e54fb07b9b7`.
- `projectctl-full-regression` run 47974279229: success on that exact main SHA.
- `release` run 47974279209: success on that exact main SHA.

## Exact remaining boundary

The existing append-only rework history, split/merge lineage, persistence and temporal genealogy queries were revalidated. `ExecuteApprovedReworkDirective` remains absent. The repository still lacks the authoritative approved-directive lookup, lifecycle transition producer interface and frozen protected-command binding for target, actor, WorldID, proposal/version, state revision, expiry, policy and idempotency. `ReworkDirective` provenance strings are not authorization. Implementing protected execution without those bindings would invent authority semantics.

The 138-test run does not exercise `ExecuteApprovedReworkDirective` or integrated real-lineage consumer acceptance. DEP-029 remains a HARD `INTEGRATION@COMPONENT_READY` edge with status NOT_READY; it is recorded at its declared later-stage gate. No aerospace-factory performance or production claim is made.
