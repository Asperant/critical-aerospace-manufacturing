# Core Simulator identity snapshot readback — 2026-12-19

Applicable requirements: FR-CORE-001, FR-CORE-002, FR-CORE-013.

## Result

The isolated Compose `demo-simulator-producer` made a real authenticated request
to the isolated Core service using the `cap-simulator-history` client and its
exact `core:simulator-identity:read` scope. Core returned HTTP 200 for
`core.simulator-identity-snapshot.v1` after the identity query transaction
boundary fix. A second live request with the same valid context and no bearer
token returned HTTP 401 before the query had any effect.

## Binding

- World: `DEMO-WORLD`
- Simulator run: `demo-primary-b75df830-717d-48c9-9104-d52c9181ac56`
- Branch: `PRIMARY`
- Core order: `DEMO-ORDER-001`
- Core snapshot digest: `sha256:557a4d92140b934aea285bfb71fe54eabb49a5f07b7d35d20de50c9e153a5f9a`
- Route: `DEMO-ROUTE`
- Lots: `DEMO-LOT-001`
- Equipment: `DEMO-CNC-01`
- Product family: absent
- Serialized components: none

## Eligibility

This readback verifies the authenticated transport and exact-context response.
The isolated stack contains only the demo-seeded Core order/lot/route and a
synthetic Simulator physical snapshot. It does not establish a canonical product
family or serialized-component history. This response is therefore ineligible
for M2 and M3 dataset preparation and is not a Simulator history export
artifact. No production identity, label, Oracle value, or fixture-derived
predictive input was added.

## Reproduction boundary

The stack used its isolated Compose project and state directory; the healthy
shared acceptance stack was not changed. The Core image was built from the
WP-CORE-001 transaction fix on this PR branch over the already built isolated
demo-runtime image (`sha256:ea68d6ac39529dbf8cb4e4933c581fb34a0a9e09e40748694f139de8ff7f9cc4`).
No credentials or tokens are included in this evidence.
