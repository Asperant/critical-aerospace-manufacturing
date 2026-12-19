# WP-CORE-004 closeout — part 1

Owner: Asrın Dündar (Asperant). Date: 24 October 2026.
Branch: `wp/WP-CORE-004-temporal-genealogy`.
Implemented product head reviewed: `342ca511c698ee9c217c0973cd6802c115ba3e32`.
This document belongs to its containing closeout commit. It reconciles existing
engineering evidence, not Plane state or acceptance/readiness certification.

## Completed slices and evidence bindings

| Capability | Implementation commit | Retained evidence | Focused result recorded at that revision |
|---|---|---|---|
| Immutable directive-linked rework history model | `5a858a9facf3b384f8cd3af74be923fad63166e5` | [SLICE1.md](SLICE1.md) | 23 model tests passed |
| Append-only relational rework persistence | `d82b74f2a8f75748b90d5179042152b731f6b35a` | [SLICE2.md](SLICE2.md) | 24 PostgreSQL tests passed |
| Immutable split/merge temporal lineage model | `e0da2ec387d5ccfee428dd147028fcd851446b71` | [SLICE3.md](SLICE3.md) | 38 model tests passed |
| Relational split/merge lineage persistence | `6c140b8ad7f2ce89c1ecbc6dca18595d0b9201b1` | [SLICE4.md](SLICE4.md) | 30 PostgreSQL tests passed |
| Stored genealogy and equipment exposure query interface | `342ca511c698ee9c217c0973cd6802c115ba3e32` | [GENEALOGY-QUERIES.md](GENEALOGY-QUERIES.md) | 24 PostgreSQL tests passed; bounded synthetic WP-NORMAL sanity recorded |

These are separate historical focused runs, not a newly executed combined suite
or a current-head CI pass. Each source record retains its environment, exact
commands, limitations, negative paths and static/canonical check results. No
historical evidence is deleted or promoted to final accepted evidence. Earlier
start/transition-denial records remain historical only, not current blocker truth.

FR-CORE-009 is partially realized by rework values/history persistence;
`ExecuteApprovedReworkDirective` is not implemented. FR-CORE-010/011 have model,
persistence and ancestry reads; FR-CORE-012 has stored component/lot history and
actual equipment/time exposure reads. RTM references identify those actual files.
Coverage stays ALLOCATED; final evidence stays NOT_YET_EXECUTED. No accepted
EvidenceID, full-WP completion, current-head CI, real producer integration or
post-merge validation is claimed.

## Exact remaining blocked requirement

`ExecuteApprovedReworkDirective` is blocked by missing authoritative approval
lookup, lifecycle transition interface, and frozen protected-command contract.

Concrete missing bindings on this branch:

- No authoritative pre-execution approved-directive source or approval verifier
  exists. The persisted `approval_state`/`policy_state` strings are historical
  provenance, not authenticated approval or authorization. The current repository
  inserts directive snapshots as part of an already-supplied execution segment;
  it is not an approved-but-unexecuted directive registry.
- `SerializedComponent` has identity/revision/lot reference but no manufacturing
  lifecycle state or transition interface to validate and atomically apply legal
  rework execution. Core's Plane transition tooling is not such an interface.
- No frozen `ExecuteApprovedReworkDirective` protected-command contract binds
  target, actor, WorldID, proposal/plan version, state revision, expiry, policy and
  idempotency. The normative final reconciliation in
  `docs/01_Master_Project_Specification.md`, "One identity per protected action",
  requires those bindings to be frozen in the applicable contract WP before
  protected execution. Existing BFF command routing does not define them.

The previous statement that this gap was currently owner-executable is corrected:
it is an unimplemented product requirement with missing prerequisite bindings,
not another independently executable history/query slice. There is no verified
owner-executable remainder on the inspected branch while those bindings are
absent. This does not cancel or complete the requirement, declare another WP DONE,
certify readiness or manufacture a new canonical dependency edge. Existing
DEP-029 integration requirements and broader real-lineage/acceptance evidence
remain unproven. Producer/contract work must supply the actual bindings before
this command can be implemented without inventing approval/lifecycle semantics.

## Branch verification and part 1 boundary

Compared with fetched `origin/main` at
`471a9b19dbd1319727443cee4f50215a371af716`, the reviewed branch contains seven
WP-CORE-004 workstream commits: two start/denial evidence commits and five product
slice commits. The product diff is confined to manufacturing-core, its focused
tests/runbook, this WP's evidence and FR-CORE-009…012 realization references.
There are no control-plane, other-WP, approval-binding or lifecycle changes.
`git merge-tree --write-tree origin/main HEAD` reported no conflict before the
closeout documentation change. Local product HEAD matched the remote WP branch.
The containing closeout commit changes only evidence/trace/runbook documentation.

Only whitespace, canonical-document validation and read-only branch/PR checks
are performed for part 1. Broad tests are not run; earlier focused results are
not rerun or relabeled. A normal non-draft development PR carries the implemented
scope and this exact open blocker. Opening it is not MERGE_READY or DONE. CI is
not awaited. Plane/lifecycle, AUTO_NEXT, protected bindings and the two existing
untracked Asrın audit files remain untouched.

## Resumable checkpoint update — approved rework command

Updated 2026-12-11 for the authorized WP-CORE-004-only continuation. The
earlier blocker above is historical: Campaign 02 has now published the
versioned approval-verification request, verification result, and consumption
receipt contract in PR #377. This implementation is pinned to the supplied
PR #377 head `792264f388b5c6b7758337c9dbfecf13ae42278b` and comment
`7606320018`; it does not import or assume that unmerged producer is on main.

The isolated implementation branch is
`wp/WP-CORE-004-approved-rework-execution-20261210`; implementation commit
`70cce76b81760662bfdba5eff66167d967197e22`, based on current main
`fb0e94e6cf5434db232f61b457923f1a73f65d30`. It adds the Core v1 command
contract/handler, exact approval-binding and receipt validation, Core durable
idempotency, lifecycle/target/route revalidation, and one append-only command
genealogy fact committed with the Core outcome. HITL verification and
consumption remain separate external calls. The new Core command contract is
registered as its own v1 family; the existing generic operational-command.v1
schema remains hash-unchanged. A receipt is not treated as Core
execution; no cross-service atomicity or physical process execution is claimed.

PR #445 is open at
https://github.com/Asperant/critical-aerospace-manufacturing/pull/445 from this
branch; implementation commit is `70cce76b81760662bfdba5eff66167d967197e22`.
Resume integration acceptance only
after Campaign 02 PR #377 is merged and its schema/implementation is available
on main; then bind the real trusted transport and run focused negative-path,
PostgreSQL transaction/idempotency, and required CI checks. DEP-029 remains a
HARD `INTEGRATION@COMPONENT_READY` gate. WP-CORE-004 remains incomplete; no
DONE or integrated acceptance claim is made. This session ran Python syntax
compilation, JSON parsing and `git diff --check`; no test suites or external
integration runs were run.

### 2026-12-11 continuation checkpoint

CI for earlier PR head `487869bf761422ecf1f43a7cba6e48729dabcb28` found two
implementation-owned issues: the command record had changed the existing
`lot-operational-semantics.v1` model/schema, and migration integration checks
did not yet include the new append-only table. Commit
`b6e403e` removes that v1 wire change and exposes approved-command genealogy
through a separate Core repository read, while retaining the command record
inside the same transaction as Core idempotency acceptance. Migration table
expectations and isolated cleanup now include `rework_command`.

The update also fixed Ruff findings and the exact central registry ID list in
`d160c7d`. Local Ruff check/format, Python source compilation and
`git diff --check` passed. PR #445 is now at
`b6e403e` (branch above); current-head CI is running. The preceding CI showed
436 unit tests passing with two v1 schema/fixture mismatches, plus migration
integration failures caused by the omitted new table; those failures were
addressed without weakening checks. No claim is made about the current run
until it completes. PR #377 remains unmerged and the implementation remains
pinned to its published `792264f388b5c6b7758337c9dbfecf13ae42278b`
interface. Resume integrated acceptance only after that producer is available
on main; no other Campaign 01 PR was restarted.

### Current PR and CI checkpoint

Implementation branch head is `ae7f25e2914538b30cd037195c375c95f3a54ed7`;
PR #445 remains open. The PR description now uses the exact `Requirements
(stable IDs, or NONE — reason):` field required by TL-13. The CI job that had
failed on the earlier PR-body snapshot was rerun before this description edit
reached its workflow event; a fresh head run is needed to validate the current
body together with the implementation.

At `ae7f25e`, PR static, contract, and projectctl checks passed. The push unit
suite passed, including the migration inventory parser compatibility; the
PR unit workflow's only recorded failure was the stale Requirements-field
snapshot. PR integration is skipped. The separate push integration job failed
in unrelated WP-TWIN-002 stale-state browser acceptance and is outside this
WP's owner scope. Release plan/build checks passed. No Core integration,
transactional PostgreSQL acceptance, or post-merge evidence is claimed.

### 2026-12-11 migration collision and resume checkpoint

PR #445 is currently open at branch
`wp/WP-CORE-004-approved-rework-execution-20261210`, head
`a3081e584e48398c3ca46dc60dd17a891be0b69e`. Its Alembic revision is
`0008_approved_rework_command`, with `down_revision = 0007_lot_lineage`.
PR #426 is also open at branch `wp/WP-CORE-005-release-hold-event-7621e77`,
head `947aaec9b47890f4c29e2820c132d02b85d2e442`; its Alembic revision is
`0008_hold_release_event`, also with `down_revision = 0007_lot_lineage`.
Neither PR is merged, so neither `0008` is in main's migration history.
Existing migration history through `0007_lot_lineage` remains unchanged.

Reserve this ordering rule before either PR merges: the first of #426 and #445
that is actually merged keeps its current `0008` revision and its parent at
`0007_lot_lineage`. Before the other PR merges, rebase it on the merged first
PR and rename only its still-unmerged additive migration to `0009`, set its
`down_revision` to the first PR's exact `0008` revision, and update its paired
SQL filename, Core migration-runner version/registration, and migration
expectations consistently. Do not rewrite an applied migration or merge a
second head. If the merge order changes, apply the same rule to the actual
first merged revision; do not preselect a winner based on PR number. Verify
the Alembic graph is a single linear head before merging the second PR.

PR #445 remains explicitly dependent on Campaign 02 PR #377's trusted
verifier contract, pinned to head
`792264f388b5c6b7758337c9dbfecf13ae42278b` and comment `7606320018`.
PR #377 is still open at that head. This migration reservation does not
resolve that dependency or authorize integrated acceptance/merge of #445.
Resume its dependent integration only when #377's agreed schemas and producer
are available on main; apply the migration renumbering dictated by the actual
merge sequence before either colliding branch is merged. No implementation,
migration, or test files were changed for this checkpoint.

### 2026-12-19 current-main resume

Current main is `2863af13c7edd06e73b10e6ac0fc5fbc3110c968` after PRs #506,
#507 and #508. PR #377 has merged, and the current branch implements the
versioned `ExecuteApprovedReworkDirective.v1` handler against its published
request, verification-result and consumption-receipt schemas. Its exact binding,
current revision/route/visit/operation checks, expiry, durable idempotency,
append-only genealogy and transactional Core write are covered in the branch's
unit, contract and PostgreSQL integration tests; verifier and consumption
remain distinct from proof of execution, with no cross-service atomicity claim.

The two historical `0008` collisions are resolved by a sequential plan matching
the current PR work: #426 carries Alembic revision `0010_hold_release_event`
after `0009_schedule_activation` (its Core ledger/SQL name is
`0010_material_hold_released_outbox`); this branch renames only its unmerged
additive migration to `0011_approved_rework_command`, with down-revision
`0010_hold_release_event`.
Existing revisions are unchanged and the single-head Alembic graph must be
verified after #426 merges. PR #426 head `bb02b10ab82d226d9d034041a2915cb98c6289ae`
is rerunning required CI after the base advanced to #508. This WP-CORE-004
worktree is at `0fc1525a50550c64e08bb8a477c371cff73ed945`; its implementation
has not yet been pushed to PR #445 or tested against the merged #426 migration.

## 2026-12-19 current-main resume checkpoint

Current `origin/main` is `f0fc8035c9feeb84ff449be8a82f0dda43d54d4d` and includes
PR #377 (trusted HITL verifier), #426 (hold-release outbox), #384 (durable
Twin projection), and #383 (Core simulator/Twin integration). PR #445 was rebased
on this current main, including #514. Its migration now follows the
actual merged Alembic chain: #426 revision `0010_hold_release_event` follows
`0009_schedule_activation`; #445 revision `0011_approved_rework_command` has
`down_revision = 0010_hold_release_event`. No applied migration was rewritten.

The implementation's transport models are checked against the three versioned
schemas merged by #377: `approval-verification-request.v1`,
`approval-verification-result.v1`, and `approval-consumption-receipt.v1`. Core
checks the exact canonical binding digest, request and authenticated consumer,
policy version, expiry, approval quorum and distinct approvers, then matches the
consumption receipt to the same approval records, idempotency key, digest,
consumer and expiry. It does not treat the receipt as Core execution evidence.
Core's command idempotency outcome and append-only genealogy insert remain in one
PostgreSQL transaction; the code makes no cross-service atomicity claim.

PR #445's last full PostgreSQL integration job passed. Its prior static job failed
only because `test_rework_persistence.py` was not Ruff-formatted; that file is now
formatted. The branch has been rebased on `80792ec`; a new current-head workflow
is required before merge. This checkpoint does not claim current-head CI, merge,
post-merge validation, DEP-029 integration acceptance, or WP DONE.
