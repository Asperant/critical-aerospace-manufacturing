# Core product-family identity snapshot implementation slice

Date: 2026-12-18
Branch: `wp/WP-CORE-001-product-family-ref`
Change record: CHG-092

## Implemented

- Added forward-only Core migration `0008_product_family` with the canonical
  `core.product_family` table and nullable `production_order.product_family_id`
  foreign key. Existing production orders remain unassigned; the migration does
  not seed identities.
- Added Core `ProductFamily` and family-bearing order read models.
- Added the additive `core.simulator-identity-snapshot.v1` query. It returns the
  exact Core family, order, route/visit, lot, serialized-component and equipment
  identities/revisions, echoes explicit world/run/branch context, and computes a
  reproducible SHA-256 content digest under a repeatable-read, read-only query.
- Kept `core.order-query.v1` and its schema/fixture wire shape unchanged. The
  digest is not a database revision, freshness proof, signature or evidence of
  Simulator correspondence.
- Added a schema fixture containing only synthetic `TEST-*` identities for
  contract tests. It is not runtime data, training data or acceptance evidence.

## Executed verification

- `services/manufacturing-core/tests -m 'not integration'`: **467 passed,
  125 deselected**.
- Contract registry, naming, producer authority and Core contract checks:
  **186 passed**.
- Ruff lint and format checks passed; Pyright reported 0 errors.
- `projectctl validate`: exit 0. Existing documentation precision warnings remain.
- `cap_trace drift --strict` and `mfgctl trace drift --strict`: no drift.

The focused real PostgreSQL migration/query test is added in
`tests/persistence/test_identity_snapshot_v1_round_trip.py`; it has not run
locally in this environment. CI must verify migration 0008, restricted-role
reads/inserts, the family foreign key, and v1 compatibility before merge. This
slice does not provide Core-to-Simulator authentication or establish an active
Simulator/Core revision correspondence. It does not unblock M2/M3 by itself and
claims no dependency or WP readiness/completion.
