# WP-CORE-001 — HTTP context boundary local verification

Implementation commit: `08a9ea230e6f2b444575ace0fceb51c5abead7d3`
Base main: `7830b6c4e0e9f1e1a7b9bc7ce05e4eb0c643202f`
Binding: `BIND-EVT002-HTTP-CORE`
Requirements: FR-CORE-001, FR-CORE-002, FR-CORE-013

## Implemented boundary

`manufacturing_core.http_context` binds exactly operation `core.order-query`,
version `1`, to the existing `core.order-query.v1` request model and query
function. The boundary's explicit `request_world_id` must equal the supplied
trusted context's `world_id` byte-for-byte. Correlation, optional
causation, trace ID and typed clock context are retained without normalization.
Wall-clock context must be an aware UTC instant; simulation time uses the shared
run-bound `SimulationTime` type. The context carries no actor, role or permission
claims and grants no authorization.

This is the internal Core boundary artifact. Per CHG-035 it adds no route,
header or wire payload schema. It does not authenticate raw HTTP input: a future
transport composition must supply this object only after server-side identity
and world-scope validation. `core.order-query.v1` remains a read of canonical
Core state and does not become a world-specific projection.

## Verification at implementation commit

- Core non-integration suite: **438 passed**, 116 integration cases deselected.
- Focused Core query integration on a disposable PostgreSQL 18.6 instance:
  **3 passed**, including normal and reentrant persistence-to-query reads through
  the new context binder in a read-only transaction. The disposable database,
  generated roles and container were removed by the fixture/cleanup.
- Manufacturing Core Pyright: **0 errors, 0 warnings, 0 informations** using
  the locked CI environment.
- Ruff check and format check: **passed**.
- Trace validation: **PASS**, 306 requirements and 3,046 edges.
- `projectctl startability WP-CORE-001`: **STARTABLE** on current main.
- Pre-merge `projectctl check-done WP-CORE-001`: **UNKNOWN**, as expected before
  exact-main post-merge evidence exists.

## Remaining acceptance

This record does not claim a deployed or live BFF-to-Core HTTP exchange, browser
authentication, Keycloak identity propagation, or WP-EVT-002 integration
acceptance. The Operations BFF composition currently has no Core backend adapter;
that transport hookup and the applicable integrated acceptance remain pending.
No integrated manufacturing scenario or real-factory behavior is claimed.
