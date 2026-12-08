# WP-EVT-002 — scoped implementation and evidence reconciliation

Accountable owner: Asrın Dündar (Asperant), authorized development session.
Assessment date: 2026-10-25. Branch: wp/WP-EVT-002-typed-envelope.
Assessed implementation head: `ea8f6043b23588b496eda593e8c306b0b5c3c357`.
Reconciliation revision: the commit containing this file. This is trace/evidence
work only, not new runtime implementation, requirement acceptance or WP DONE.

Owner-executable implementation work remaining: NO

This assessment applies to the current published contracts and available bindings.
Owner-executable envelope/library/schema/fixture/WorldID-guard work is implemented;
this change reconciles its references. The WP's unimplemented propagation/runtime
obligations remain in scope. They require actual producer/consumer/transport inputs,
not invented adapters or subjects. No lifecycle, blocker/deferred-slot operation,
PR, merge, policy deployment or readiness certification is requested by this file.

## Exact implementation and historical execution bindings

| Slice | Source commit | Implementation / concrete test asset | Existing evidence and actual focused result |
|---|---|---|---|
| Typed envelope, ID roles, UTC/simulation time | `fb552ba17acf62a009046794b5a87f7f9b2f8139` | `packages/contracts/src/cap_contracts/envelope.py`: `new_event_id`, `EventEnvelope`, `EntityReference`, `SimulationTime`; exports in `packages/contracts/src/cap_contracts/__init__.py`; `ci/tests/test_event_envelope.py` (TEST-EVT-002-001) | `evidence/WP-EVT-002/SLICE1.md`; RUN-EVT-002-SLICE1-LOCAL-001; **103 passed in 0.51s** |
| Metadata schema and synthetic canonical fixtures | `82d108ce844dc501c7ee876def836b6dcd624abf` | `packages/contracts/schemas/event-envelope.v1.schema.json`; `packages/contracts/fixtures/event-envelope.utc.json`; `packages/contracts/fixtures/event-envelope.simulation.json`; `ci/tests/test_event_envelope.py` | `evidence/WP-EVT-002/SCHEMA-SLICE.md`; RUN-EVT-002-SCHEMA-LOCAL-001; **156 passed in 0.61s** |
| Consumer-side exact WorldID guard | `ea8f6043b23588b496eda593e8c306b0b5c3c357` | `packages/contracts/src/cap_contracts/envelope.py`: `validate_world_scope`; package export; `ci/tests/test_event_envelope.py` | `evidence/WP-EVT-002/WORLD-SCOPE-SLICE.md`; RUN-EVT-002-WORLD-SCOPE-LOCAL-001; **181 passed in 0.63s**, including 25 new scope cases |

Each recorded command was the repository-pinned `uv run --project ci --locked
pytest -c ci/pyproject.toml ci/tests/test_event_envelope.py -q`. These are historical
executions, not rerun in this reconciliation. Counts overlap as the suite grew;
they are not independent totals. The engineering run labels are not sealed
EvidenceIDs. Per-slice static checks, corrected initial failures and limitations
remain in the original evidence documents and are not overwritten.

## Requirement dispositions

| Requirement | Implemented / exercised portion | Exact focused assets | Unresolved acceptance |
|---|---|---|---|
| FR-EVT-002 | UUID4 generation for a new fact, explicit durable identity field and preserved EventID across metadata replay/round-trip | `test_generated_event_id_and_replay_identity`, `test_valid_round_trip`, `test_missing_required_metadata_rejected`, `test_published_fixtures_schema_model_round_trip` in `ci/tests/test_event_envelope.py`; all three slice records above | FIXTURE_ALLOWED/EV-L2/CI remains the canonical boundary. Source-bound CI supports this portion; no sealed accepted evidence or full requirement acceptance is asserted. Actual durable producer adoption remains outside this static proof. |
| FR-EVT-003 | Distinct CorrelationID/CausationID/TraceID fields and root-null semantics; preservation through metadata serialization | `test_causal_and_trace_ids_preserved`, `test_generated_event_id_and_replay_identity`, `test_published_fixtures_schema_model_round_trip`; Slice 1/schema evidence above | Propagation middleware, TEST-OBS-TRACEPROP, actual HTTP/NATS/Temporal boundaries, downstream adoption and AV-SCEN-01 are **NOT_YET_EXECUTED** for this WP. REAL/EV-L3/CI + INTEGRATION acceptance remains pending. |
| FR-EVT-004 | Required WorldID and exact, non-mutating expected-world guard; fail-closed missing/malformed input and mismatch, with redacted errors | `test_missing_required_metadata_rejected`, `test_world_scope_match_preserves_exact_envelope`, `test_world_scope_mismatch_is_exact_deterministic_and_redacted`, `test_world_scope_missing_expected_world_rejected`, `test_world_scope_malformed_expected_world_rejected`, `test_world_scope_malformed_envelope_world_rejected_before_guard`, `test_world_scope_missing_envelope_world_rejected_before_guard`; World-scope evidence above | Runtime tagging/admission and real consumer enforcement, AV-SCEN-09/10, REAL/EV-L3/CI + INTEGRATION acceptance remain pending. A pure guard is not integrated cross-world mutation/isolation proof. |
| NFR-DATA-008 | Explicit UTC observation versus tagged UTC/simulation occurrence; finite simulation seconds/run ID, calendar/clock validation and canonical fixture round-trip | `test_explicit_utc_and_simulation_time_meanings`, `test_non_utc_direct_timestamps_rejected`, `test_invalid_simulation_time_rejected`, `test_ambiguous_occurrence_rejected`, `test_utc_schema_and_model_reject_invalid_calendar_and_clock`, `test_utc_schema_and_model_accept_boundary_dates`, `test_simulation_numbers_remain_seconds_without_utc_conversion`; Slice 1/schema evidence above | No further static/fixture implementation identified. Formal **persisted real-time evidence** and its zero-ambiguity measurement at REAL/EV-L2/CI remain pending; `observed` remains null. No persisted-evidence acceptance is inferred from serialization. |

Only these four RTM entries and WP-EVT-002's WBS implementation/evidence references
change. Requirement wording, owners, architecture allocation, verification families,
scenario IDs, acceptance modes/targets, measurement/threshold and DoR/DoD remain
unchanged. REALIZED_BY references are explicitly partial where middleware is absent;
those portions retain TBD_BY_IMPLEMENTATION. Coverage/planning/evidence advance
only to EVIDENCE_PENDING. EVIDENCED_BY stays empty: no immutable EvidenceBundle is
invented. The WBS historical planning status is not treated as live Plane state.

## Read-only implementation-head CI observation

At exact implementation SHA `ea8f6043b23588b496eda593e8c306b0b5c3c357`, GitHub's
check-runs API reported all six checks completed with SUCCESS:

- `t1-static`, `t1-unit`, `t1-contract`, `t1-integration` and `ci-gate`:
  https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/40198179499
- `projectctl`:
  https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/40198179458

This session only read those existing results; it launched no tests or CI runs.
Existing `.github/workflows/ci.yml` runs `ci/tests` in its CI tooling step, which
discovers the envelope suite, and `ci/scripts/check_contracts.py` discovers tracked
`*.schema.json`. No additional CI wiring is required for these artifacts. Generic
CI integration success is not envelope adoption or the missing propagation/time
scenario evidence. This observation applies to the implementation SHA only; future
reconciliation-head CI and merge/post-merge results are not asserted in advance.

## Exact remaining runtime and acceptance dependencies

- **HTTP:** `services/operations-bff/src/operations_bff/api.py` has per-request
  server-generated correlation and a conditional overview path. `OverviewQuery`
  carries WorldID/correlation/as_of, but `composition.py` has no real backend
  reader adapter and leaves overview disabled by default. Core's `query_v1.py`
  is transport independent. Real request/response and trusted-context bindings
  must exist before cross-service propagation can be implemented or accepted.
- **NATS:** EVT-001's StreamDefinition/catalog/permissions are static primitives;
  the sole real registered Core exemplar is a synchronous query. EVT-003 supplies
  generic `JetStreamConsumer.bind`/identify/admit hooks, not a production publisher,
  subject/durable binding or adopted application consumer. Actual producer/outbox,
  publication bindings and real broker/runtime integration must be supplied.
- **Temporal:** no real workflow/activity context/interceptor implementation was
  identified in the scoped source. Actual workflow/activity inputs and propagation
  hooks must exist; a synthetic workflow would not satisfy this obligation.
- **Evidence and operation:** TEST-OBS-TRACEPROP, real HTTP/NATS/Temporal
  propagation, downstream consumer adoption, persisted formal UTC/simulation-time
  evidence, AV-SCEN-01/09/10, applicable runtime observability/correlation/health
  and operator runbook acceptance remain pending. The shared package documentation
  and redacted errors do not stand in for runtime operational acceptance.

DEP-021 remains this WP's only inbound canonical START edge, already accepted
narrowly for its metadata task; no new gate is invented. DN-CORE-OUTBOX and
DN-RT-NATS integration inputs correspond to DEP-024/025 on DN-EVT-SPINE, not new
EVT-002 START edges. Full DN-EVT-CONTRACTS readiness remains unproven. This memo
does not by itself satisfy CHG-024's exact own-edge parking proof or release a
slot. The WP stays incomplete; no VALIDATING, DONE or deferred-wait claim is made.

Schema/Python input-language limitations remain as documented in SCHEMA-SLICE.md
and the package README; this trace edit neither changes nor hides them.

## Later implementation update — 2026-11-23

This update supersedes only the earlier NATS-boundary finding for the current
main revision. PR #230 (`e5ae179cb0c2ffc37e150bc90898542d6738a1f7`) added the real
Core transactional-outbox → JetStream publisher and durable Twin consumer path.
PR #234 added assertions in `ci/integration/test_core_outbox_twin.py` that capture
the envelope received by that consumer and compare EventID, CorrelationID,
CausationID, TraceID, WorldID, OccurredAt and ObservedAt with the committed Core
event. The test therefore verifies preservation across the actual NATS transport;
it does not infer metadata from the broker configuration.

The PR-head real PostgreSQL 18 + JetStream integration passed in run
`45234081049` at `9fa0f57cb681dd6433835360f1c29e88f9509eab`. After merge, exact
main `b9ef0c56724f86892c86a205104d0684819e7cdd` passed T1 integration in run
`45235694349` and the full project-control regression in run `45235694236`.
These are source-bound CI results, not sealed EvidenceIDs or whole-WP acceptance.

## Current Core → NATS → Twin path — 2026-11-25

PR #247 (`97f9b1d23f4c6b77a4542b05bbd7114d989c6ee6`) merged as
`18d7b7408b39ce0eedc95c681d9835d23d2d4031`. The integration source now invokes
`PlaceLotOnHold` through `CoreTransitionService`, verifies the accepted hold and
command identity, reads the same-transaction `LotHeld.v2` outbox record, exercises
PostgreSQL 18 + JetStream ACK/retry deduplication, and verifies envelope fields at
the durable Twin consumer and persisted projection.

The PR-head real PostgreSQL + JetStream T1 integration passed in run
`45619550778`. At exact main SHA `18d7b7408b39ce0eedc95c681d9835d23d2d4031`,
T1 integration passed in CI run `45620641498` (job `139227628311`), the full
projectctl regression passed in run `45620641481` (job `139227535494`), and the
release workflow passed in run `45620641478`. These exact-main checks are
source-bound validation, not sealed EvidenceIDs or whole-WP acceptance.

The integration uses an administrative connection for Twin persistence in its
disposable test database; it does not prove deployed consumer-role permissions.
It covers one matching-world `LotHeld.v2` path only. A real mismatched-world
negative, other event types, HTTP/Temporal propagation, the five-minute broker
outage/drain, TEST-OBS-TRACEPROP and AV-SCEN-01/09/10 remain unexecuted. This
update supersedes the earlier direct-insert/no-command description for current
main. WP-EVT-002 and WP-CORE-005 remain incomplete; no EvidenceID or DONE claim
is created.

Remaining boundaries are unchanged: the Operations BFF has no real Core backend
reader/HTTP propagation binding; no Temporal workflow/activity hooks exist; and
the string TraceID field is preserved without W3C span-context/link propagation
(the envelope has no span_id). TEST-OBS-TRACEPROP, persisted formal time evidence,
downstream adoption, AV-SCEN-01/09/10 and full WP acceptance remain
NOT_YET_EXECUTED. No DONE or owner-acceptance claim is made.

## Reconciliation validation

Only canonical trace/catalog validation, scoped reference/change checks and diff
hygiene were run for this documentation-only change:

- `projectctl validate --json`: **PASS**; 634 source diagnostics remain WARNINGs,
  not readiness or acceptance evidence.
- `projectctl catalog-lint --base ea8f6043b23588b496eda593e8c306b0b5c3c357 --json`:
  **PASS**, zero issues; readiness and evidence remain **NOT_CERTIFIED**.
- Scoped source/reference validation: **PASS**. Only the four named RTM records
  changed; all their other canonical fields are identical. Only WP-EVT-002's
  repository-reference/expected-evidence fields changed in WBS. Ten referenced
  document/artifact paths and every named concrete test resolve; eleven historical
  source-commit/artifact bindings were verified with `git cat-file -e`.
- `git diff --check`: **PASS**.

No product test, broad suite, service/infrastructure run or lifecycle write was run.

## Current-main evidence refresh — 2026-12-07

At source main fa1115f26da69db0b2a0da1ff479dcea1d964647, the envelope suite passed 181 tests in 0.67s. The real disposable PostgreSQL 18.6 + NATS JetStream 2.10.22 Core-outbox/Twin integration passed both tests in 4.05s, covering PlaceLotOnHold and DispatchLot propagation, ACK/retry behavior and durable Twin projection. Current-main trace validation and strict drift passed; exact-source-main ci, projectctl-full-regression and release runs 47815615408, 47815615406 and 47815615571 succeeded.

Run and artifact references: RUN-EVT-002-CURRENT-MAIN-FA1115F-20261207 and EVID-WP-EVT-002-CURRENT-MAIN-FA1115F-20261207. The RTM binds these as partial evidence while preserving EVIDENCE_PENDING.

The BFF HTTP adapter remains unavailable because the exact Core route/wire binding is not specified under CHG-035. Temporal workflow/activity propagation remains a WP-AUTO-001 output owned by Batuhan. Cross-world broker rejection, TEST-OBS-TRACEPROP, persisted formal time evidence and AV-SCEN-01/09/10 remain pending. This refresh makes no full acceptance or DONE claim.

## Current-main evidence refresh — 2026-12-08

At source main `2984906c2b84d38690b32fabe5d7ddb3311f1575`, the locked event
envelope suite passed 181 tests in 0.66 s. The isolated real PostgreSQL 18.6 +
JetStream 2.10.22 Core-outbox/Twin integration passed both tests in 9.90 s.
Alongside the existing PlaceLotOnHold/DispatchLot, durable projection and
ACK/retry coverage, it delivered a valid envelope with the wrong WorldID through
the broker; the consumer rejected it without processed-message ledger or
projection mutation. One initial invocation failed during PostgreSQL fixture
startup before test bodies ran; after logs and readiness checks confirmed the
transient init-server transition, one rerun passed without code changes. The
dedicated containers were stopped after the run.

Exact-main `ci` run 48068711945, `projectctl-full-regression` run 48068711630,
and `release` run 48068711500 succeeded. T1 integration was skipped by the main
path-scope gate; the separate isolated integration run above exercised the
broker/database path. Trace validation and strict drift passed with zero
findings/no drift. The RTM binds the run and evidence bundle for FR-EVT-002,
FR-EVT-003, FR-EVT-004 and NFR-DATA-008 while preserving all four evidence states
as `EVIDENCE_PENDING`; the NFR observed value remains null.

The current BFF includes PR #310's typed session-derived context binder, but
there is still no approved Core HTTP route, wire schema or service-auth mapping.
The actual HTTP backend binding remains unavailable under CHG-035. Temporal
workflow/activity propagation remains a WP-AUTO-001 output owned by Batuhan.
`TEST-OBS-TRACEPROP`, persisted formal-time acceptance, broader downstream
adoption and AV-SCEN-01/09/10 remain outstanding. This refresh records partial
current-main evidence only; no requirement-state promotion, DN-EVT-CONTRACTS
readiness, full WP acceptance or DONE claim is made.
