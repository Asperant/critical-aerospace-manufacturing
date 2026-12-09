# WP-TWIN-001 current-main revalidation — 2026-12-07

Canonical current main: `aed7e7e3378468519ebc84f9b2fa2ea17378b999`.
Implementation closure: PR #269, merge `eb1319f8753ea4ff829557d7f4e9df4abd3892ba`.
Canonical context and `projectctl startability WP-TWIN-001` were refreshed at
this exact main; result: `STARTABLE`, with no HARD + START blocker.

## Fresh current-main verification

- Twin non-integration suite: **26 passed, 6 integration tests deselected**.
- Real PostgreSQL projection, ledger, restart, sequence-gap, catch-up and
  recovery suite: **6 passed in 21.94 seconds** against a dedicated disposable
  PostgreSQL 18.6 instance.
- After rebinding the trace run/bundle IDs in this evidence-refresh worktree,
  trace validation: **PASS**, zero findings; strict trace drift: **PASS**. The
  worktree is based on the tested main SHA above; the trace edits change evidence
  references only.
- Exact-main CI, projectctl-full-regression and release all succeeded at
  `aed7e7e3378468519ebc84f9b2fa2ea17378b999` (runs 47848402785,
  47848402677 and 47848402640).

## Real Core-to-Twin integration binding

The real Core PostgreSQL outbox → NATS JetStream → durable Twin projection test
passed in run `RUN-TWIN-001-CURRENT-MAIN-FC09-20261207` at source main
`fc09dda1b3c3ba319c035e72b863267e35301a9a`. The relevant Twin projection and
consumer implementation, migrations/contracts, and
`ci/integration/test_core_outbox_twin.py` are byte-identical between that source
and current main. The only intervening changes under `services/operational-twin`
are README, package metadata, and WP-TWIN-003 scheduling-snapshot code/tests.
The TWIN-003 test file ran in the fresh current-main non-integration suite and
is included in this bundle at its current hash.

A separate attempt to rerun the Core-to-Twin integration on this main is
recorded in `RUN-TWIN-001-CURRENT-MAIN-AED7-OUTBOX-RETRY-ABORTED-20261207.json`.
It was interrupted after the process remained in filesystem I/O wait for
81.21 seconds; pytest reported no tests ran and the fixture created no database.
That attempt is not counted as a pass. The previously completed integration
run is reused only for the unchanged Core-to-Twin implementation/test surface.

## Acceptance boundary

The evidence establishes event-derived projection persistence, event identity
and revision tracking, real Core-to-Twin delivery, and the read-only Twin
boundary for the tested LotHeld path. The test inputs are generated disposable
engineering fixtures, not factory observations. Formal AV-SCEN-01/E2E-01,
EV-L5, deployed service-identity acceptance, broader event-family coverage and
global DN-EVT-SPINE/DN-RT-PG readiness remain open. FR-TWIN-001 remains
`EVIDENCE_PENDING`; FR-TWIN-002 and FR-TWIN-009 retain their existing scoped
EV-L2 dispositions.
