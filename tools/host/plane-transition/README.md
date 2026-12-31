# CTRL-HOST-003 — Plane workflow projection

This extends CTRL-HOST-002; the read-only queue is unchanged. CAP_PROFILE is a
trusted-team operational guard, not a security boundary between the shared ailab
UID's processes. No new identity layer, SSH change or developer-workspace change.

## Invocation

```text
cap-plane-transition <canonical-WP-ID> <TARGET_STATE>
```

Exactly two arguments; CAP_PROFILE selects the existing profile. Stdin accepts
only a bounded reason/evidence envelope, for example:

```json
{"reason":"Implementation PR is open, review requested, CI green","evidence_refs":["pr:7"]}
```

This example illustrates input; the helper fresh-reads the facts, never trusts the
reason as proof. References: `pr:N` (at most one), `run:N`, `comment:N`, or
`commit:<40-character SHA>` for starting actual work before a PR exists. At most
16 references; a commit and PR cannot be mixed. No URL, endpoint, request body,
extra input field or extra argument. Exit 0 means VERIFIED/UNCHANGED; exit 2 means
DENIED/UNAVAILABLE/unconfirmed mutation.

## Facts first; no additional confirmation protocol

| Transition | Actual evidence required |
|---|---|
| BACKLOG → READY | CHG-054 canonical start eligibility only: exact owner/assignee, known scope, no unresolved HARD + START dependency (status must be READY; a missing status is unresolved), no real BLOCKED. Cited commit, comment and run evidence must be real GitHub objects. No READY.md, DoR comment, preparation artifact, cycle scheduling or free-slot check, and READY is never a DoR PASS |
| READY → IN_PROGRESS | The same start predicate, plus a changed open canonical WP PR, or a verified caller-authored commit at exactly one canonical WP branch head with actual changes ahead of main. BACKLOG → IN_PROGRESS stays invalid |
| IN_PROGRESS → IN_REVIEW | Real open non-draft WP PR, required and observed current-head CI green; all development review requests optional |
| IN_REVIEW → MERGE_READY | Current-head CI, mergeable/clean, no real BLOCKED condition; native scope/DoR-PR/applicable pre-merge PR DoD and evidence checks; all development approvals 0 |
| MERGE_READY → MERGED | Actually merged to main, squash-compatible single-parent commit, deleted work branch, actual head CI/technical evidence |
| MERGED → VALIDATING | Actual main validation run in progress at the merge revision; queued or pre-merge runs do not qualify |

These five forward transitions require **no confirmation comment**. Existing PR
metadata/body, commits and CI runs supply the evidence. An extra JSON
comment does not make execution facts more authoritative. No GitHub write occurs.

Review is advisory for every development risk class. The helper does not query GitHub review states, compute approval quotas, require reviewer presence or use owner overrides. Actual technical, canonical, scope and evidence failures still fail closed.

## Semantic evidence remains necessary

- BACKLOG → READY needs no semantic assessment under CHG-054 (see the table above). The
  owner's DoR assessment, a free slot and scheduling remain advisory diagnostics, and
  later HARD INTEGRATION, MILESTONE_EXIT and FREEZE edges keep their later gates.
- VALIDATING → DONE: exact merged PR/current-main binding, deleted branch,
  required main CI at the merge SHA, WP-selected DoD and its own acceptance.
  Every selected DoD criterion needs its own attributable PASS and real artifact
  links; there is no additional blanket owner certification or global DoD list.
  CI-executed `TEST-*` families are verified by the aggregate required pipeline.
  Explicit non-CI verification families (scenario, benchmark, reproduction,
  inspection, demo or restore) and open owner-semantic trace notes also need an
  attributable canonical-owner PASS with real artifact links. Other WP, later-stage
  dependency, capability, final research and release gates remain at their owners.
- CANCELED: explicit human project-owner cancellation decision, not an agent's
  scope decision. Account attribution alone cannot distinguish a human from an
  agent using the same accepted account; this limitation is not concealed.
- BLOCKED / UNBLOCKED: real blocker reason/owner/work or external dependency;
  clearing binds the previously verified blocker audit ID and actual resolution,
  corroborated by a successful same-revision run after the blocker or actual resolution artifacts. No silent clearing of blockers with missing history.

Reuse **existing** PR descriptions, referenced
GitHub comments, or immutable Markdown assessments linked by those artifacts. Reviewers are not required.
No new special JSON comment, source-manifest copy, policy digest copy, or separate
transition-specific confirmation is required. Native semantic evidence uses the
canonical criterion IDs already defined in docs/08, checked Markdown checklists
or tables (`ID | PASS / N/A | assessment and artifact links`). Missing criteria,
unjustified mandatory N/A or conflicting assessments fail closed. Free prose is
not guessed into PASS. An existing linked assessment may live under `evidence/`,
`09_change/` or `project_control/`; one bounded hop, at the actual immutable revision.
Relative repository links and `repo:path` / `artifact:N` evidence are dereferenced.
File existence alone never certifies semantic correctness.

Bare `repo:path` references in prose exclude sentence-ending full stops before
whitespace or the end of the text. Internal dots remain part of the path. Code
spans (including multi-backtick spans) and Markdown link destinations are literal;
use those forms for a filename that itself ends in a dot. There is no filesystem
fallback or fuzzy matching: the resulting exact path must exist at the assessed
SHA, and traversal, missing/empty artifacts and unreadable evidence still fail
closed. A repository-contents lookup that GitHub reports as absent (HTTP 404) is the typed
missing artifact `ARTIFACT_NOT_FOUND`, never an outage and never acceptable evidence. Other
reads stay distinct and fail closed: `GITHUB_AUTH_HTTP_401`, `GITHUB_FORBIDDEN_HTTP_403`,
`GITHUB_SERVICE_ERROR` (5xx), `GITHUB_READ_TIMEOUT`, `GITHUB_RESPONSE_TOO_LARGE`,
`GITHUB_RESPONSE_MALFORMED`, and `GITHUB_READ_UNAVAILABLE` for any other failure (including
a 404 of a PR, run or comment). Denial codes never carry GitHub's stderr. See the
CTRL-HOST-003 GitHub-read regression evidence for the original punctuation case.

Comments must identify the WP and exact revision (and the actual PR when present).
PR evidence inherits GitHub attribution and actual revision. Ordinary
unrelated comments are ignored. Native blocker notes can use `Blocker owner:`,
`Blocking WP:` or `External dependency:`, and `Resolves blocker:`; owner decisions
use `Owner decision: CANCEL`. These are readable assessments, not mutation-body
fields. Legacy `cap_plane_transition` JSON comments remain optionally readable
with their original revision/policy bindings; they are not required.

Producer readiness can be an existing `DEP-ID | readiness | precise consumer and
artifact links` table. Root policy checks canonical ordered readiness levels; a
producer WP's DONE state alone is insufficient. HARD dependencies remain enforced
at their declared consumer/integration/milestone/freeze stages; they are not all
rechecked as a blanket WP-closure gate. A WP-owned integration remains required
through its selected verification family and actual evidence. Unknown gates fail
closed; no fixture is promoted to actual readiness.

Conservative canonical rework remains: IN_REVIEW → IN_PROGRESS only with draft
rework, WIP and dependencies; MERGE_READY → IN_REVIEW with actual reviewable work
and a new actual head relative to the prior verified MERGE_READY audit; DONE →
VALIDATING requires actual owner-attributed staleness evidence and running validation. Advisory review state is irrelevant. Other skips/backward transitions
are denied. CANCELED is terminal. BLOCKED is orthogonal; clearing it never revives
a terminal workflow. Merged != Done; Implemented != Tested; Tested != Verified;
Demoed != Accepted. Indicative size bands are relative weights, never day capacity.

## Root boundary and audit

- Launcher `/usr/local/bin/cap-plane-transition`; helper
  `/usr/local/libexec/cap-plane-transition`, root:root 0755.
- Credential `/etc/cap-plane-queue/credential.json`, root:root 0600, directory 0700;
  never exported to a developer environment, workspace, repository or CODEX_HOME.
- Policy `/etc/cap-plane-queue/transition-policy.json`, root 0600, generated from
  real projectctl context and canonical docs. Source/helper hashes fail closed on
  drift. Public non-secret manifest: `/usr/local/share/cap-plane-transition/`.
- Exact profile/WP/target sudo grants in `/etc/sudoers.d/cap-plane-transition`;
  no arbitrary interpreter, shell, URL or body. CAP_PROFILE + canonical owner +
  fresh Plane assignee must match; caller's real per-profile GitHub login must match.
- GitHub reads use the fixed system gh binary after dropping root, a clean
  environment and existing profile login; no copied credential or repository code
  runs as root. Plane uses fixed loopback API v1 endpoints only.
- Sole write: one constructed `{state: mapped_uuid}` or labels preserving all
  existing labels except the orthogonal BLOCKED addition/removal. No other Plane
  field, create/delete operation, arbitrary method or endpoint is exposed.
- Fresh GET before evaluation, another before PATCH, and fresh GET after PATCH;
  ownership and protected fields rechecked. One PATCH only; no blind retry or
  compensating overwrite. An external UI write can still race because Plane has
  no transactional compare-and-swap contract; uncertain readback requires review.
- `/var/log/cap-plane-transition/audit.jsonl`, root 0600 in directory 0700:
  timestamp/profile/WP/from/to/reason/evidence/result, installed policy digest and
  blocker linkage; durable INTENT before writes and VERIFIED/UNCONFIRMED after.
  No secret or raw API response. Queue and transitions share the root pacing lock.

Build unprivileged and install reviewed source from the reference control clone:

```bash
.venv/bin/python tools/host/plane-transition/build_policy.py
sudo python3 -I /srv/ailab/project/tools/host/plane-transition/install.py
```

Installer preserves credentials, audit and queue, validates sudoers, makes no API
call and restarts no service. Refresh after approved source/AGENTS/CI changes.
Rollback disables only transition sudo grants; retain protected audit/credential
and the read-only queue. Never automatically roll back production Plane state.
Tests use fixtures/mocks only; never mutate production to test transitions.

## Final advisory development review policy — CHG-018, 15 October 2026

Policy ID: `DEV-REVIEW-2026-10-15-FINAL`. CHG-018 explicitly supersedes CHG-017; CHG-017 and its intermediate 0/2 decision remain historical, unchanged. Active companion: `09_change/development_review_policy.json`; previous companion archived under `09_change/history/CHG-017-development_review_policy.json`.

| Policy ID | Scope | Required human approvals |
|---|---|---|
| DEV-REVIEW-2026-10-15-FINAL | ALL_DEVELOPMENT | 0 |

Every repository development PR, CR-0 through CR-4, normal/high risk, security/auth, protected-action-authority code, destructive migration, secrets/infrastructure, authority boundaries, platform, tooling, docs, product and research implementation has zero required human approvals. Review, requests, comments, suggestions and security advice are ADVISORY. No independent/qualified reviewer quota, self-approval rule, owner override, current-head approval or stale-approval mechanism governs development workflow. GitHub APPROVED, CHANGES_REQUESTED, COMMENTED and DISMISSED are not workflow, merge or DONE gates, and reviewer presence/absence never blocks progress. CODEOWNERS and supporting-reviewer metadata are advisory routing/domain context only.

IN_REVIEW means a real non-draft technically reviewable PR, not waiting for a human. MERGE_READY requires correct canonical WP/approved control scope and branch/PR/head binding, required actual CI/tests/canonical validation, mergeability/no conflict against current main, no out-of-scope changes, applicable DoR-PR/PR DoD, trace/evidence and applicable security/secret/static checks, and no real BLOCKED condition. Actual technical/canonical failures or ambiguity fail closed; a review state alone neither proves nor disproves these facts. Material revisions re-run technical checks/evidence. Rework follows actual revision/technical evidence, not approval invalidation.

MERGED requires an actual GitHub merge. VALIDATING requires actual post-merge validation started. Under CHG-081, DONE uses only the WP's selected DoD and owned acceptance, actual merged PR/scope, exact-merge-SHA required CI and relevant post-merge integration. It has no blanket owner certification or all-dependency gate. Owner evidence remains only for an explicit non-CI verification family or canonical open owner-semantic note, with real artifacts. Development peer/methodology review is advisory. Product HITL, security, real WP-owned integrations, research integrity and explicit human acceptance remain unchanged. Merged != Done; Implemented != Tested; Tested != Verified; Demoed != Accepted.

This changes ONLY development/GitHub/repository governance. Product HITL, protected-action approval, AuthorityPolicy, authenticated approvers, runtime self-approval prohibition, exact proposal/plan binding and execution authorization are unchanged. Project-owner scope/cancellation decisions and real product acceptance artifacts are not GitHub review approvals and are not fabricated or waived. No Plane test mutation, merge, commit or push is authorized in this pass. Existing historical approvals remain history, never requirements for a current transition.

## CHG-081 / CTRL-HOST-051 — scope-aware WP completion

An offline `projectctl check-done` result validates a compact WP-scoped evidence
record but does not authorize a Plane write. The live transition verifies current
GitHub facts. The canonical WP card's selected DoD references determine objective
checks. `TEST-*` families run in required CI; non-CI families listed on the card
and explicit open owner-semantic trace notes require owner-attributed PASS evidence.
Later-stage dependencies and another WP's downstream, capability, final research
or release acceptance are not inherited as WP closure gates. No Plane mutation,
identity guard, protected field, product HITL or CANCELED rule changes.


CI verification follows the real check → Actions run → job → named steps at the
actual SHA. Canonical validation, Changed-scope focused tests and regressions,
Requirement catalog lint and Whitespace / repository hygiene must have completed
successfully; host changes additionally
require the existing queue-security and transition-fixture steps. The complete
actual PR file list is checked for forbidden secret/runtime paths. A fresh PR read
before any mutation rejects concurrent head/branch/base/draft/merge changes.
Optional review bots and aggregate mergeable_state (which can encode human review
requirements) are not gates; actual conflict-free mergeability and current-main
compatibility are checked directly. No review API is queried. No control-item Plane
write is added; control PRs can be assessed read-only without inventing a canonical
WP or a Plane issue.


## AUTO_NEXT — CHG-019 / CTRL-HOST-004 (22 October 2026)

Canonical planning preference lives in `project_control/execution_preferences.yaml`.
Every scheduled owned WP appears exactly once; the five unscheduled WPs stay outside.
Earlier milestone/window comes first, then canonical security/data-integrity,
cross-owner enabling and milestone work, then primary work; the owner's roadmap
section 9 order is the explicit final planning tie-breaker. Current broken-main or
security incidents are not invented from titles; actual repair remains governed
by the Task Priority Rule. This artifact is priority only, never readiness/evidence.

AUTO_NEXT scans preference and skips ineligible work with precise reasons. It uses
canonical node readiness and HARD START gates, not producer-WP DONE. Later-stage
HARD gates retain their actual stage; SOFT gaps are visible. UNKNOWN is not PASS.
Existing attributable current-revision DoR/dependency assessments and exact artifacts
are required; automation never generates confirmations or certifies from planning.

Any READY, IN_PROGRESS, IN_REVIEW, MERGE_READY, MERGED or VALIDATING work prevents
automatic release of another READY. BLOCKED active work is surfaced. This conservative
automatic-release policy does not change the global implementation WIP doctrine.
After VERIFIED DONE, the owner and canonical node consumers are evaluated under the
shared lock. Only BACKLOG -> READY may be automatically written, through the existing
transition evaluator, durable INTENT, one PATCH and fresh verified readback. External
writer races fail closed and require recomputation; timeout is never blindly retried.
No assignment, cycle, module, label, title, description or dependency backfill occurs.

Run `cap-plane-queue` in the real account/profile. JSON compatibility is retained;
`display_status` explains CURRENT/READY/NO_TASK/BLOCKED. NO_TASK includes fresh
eligibility reasons; never choose BACKLOG yourself. `projectctl next` remains
planning-only. Recovery: `cap-plane-advance` for own profile; root administration:
`sudo cap-plane-advance --all`. Both use the same resolver and guards. Offline
`projectctl execution-preferences` validates coverage; `queue-preview` reads explicit
live/evidence snapshots and never authorizes or performs a transition.

Separate Linux accounts asrin/selman/batuhan/yavuz and private workspaces/profiles
are authoritative. The helper drops GitHub reads to the matching account; root-only
installed code/policy is used, never writable repository imports. CAP_PROFILE must
match the real sudo caller. Historical shared-ailab descriptions are superseded for
this workflow; no workspace permissions, SSH or profile paths are changed.
CHG-018 zero-development-approval policy remains; product HITL stays unchanged.

Deploy only merged reference source. The dedicated AUTO_NEXT installer creates a
root-only timestamped `/root` backup and rollback script before replacing helper
files, refreshes source/helper hashes, verifies sudoers and preserves audit. Rollback
restores deployment only; never replay a stale Plane DB or state snapshot. No service
restart is required. Missing evidence results in NO_TASK, never synthetic READY.

Verified MERGED contract publication and verified UNBLOCKED resolution also trigger the same guarded affected-owner reevaluation; they never imply DONE. A completed transition remains VERIFIED even if subsequent advance needs recovery.

## Proactive health — CHG-020 / CTRL-HOST-005

PREPARED is derived verified eligibility after hypothetical completion of current work,
never a Plane state or a write. The shared resolver scans canonical preference and
reports the top three future candidates, exact unverified DoR criteria and HARD START
node/level/owner/artifact gaps. A later eligible candidate may fill the buffer;
cycle remains preference, never a gate. SOFT edges do not block.

Invariant: current/READY/active work plus at least one PREPARED candidate while meaningful
scheduled backlog remains. HEALTHY means a buffer exists or backlog is exhausted;
STALL_RISK means current work without a buffer; STALLED means backlog without current
or eligible work. Required unreadable sources/auth/profile failures are UNAVAILABLE.
Idle eligible backlog is STALL_RISK until guarded release, never silent healthy NO_TASK.
Global output is PROJECT_HEALTHY only when every owner is HEALTHY.
UNKNOWN never qualifies; no assessment or evidence is generated.

`cap-plane-health` reads the real caller profile. Root runs
`cap-plane-health --all` or `cap-plane-health --all --json`.
Queue retains its status/current-task contract and adds prepared_next/health/first_blocker.
Verified lifecycle transitions recalculate owner and canonical consumer health without
writing a second READY. Existing DONE automatic advancement remains unchanged.

The root-owned oneshot/timer runs every 15 minutes with a 240-second service bound,
180-second reader bound and nonblocking shared lock. It only invokes the read-only
health command and atomically writes `/var/lib/cap-plane-health/latest.json` (0600).
Failed reads replace stale health with UNAVAILABLE; journald contains only aggregate
health/result. No daemon, Git mutation or unrelated service restart. Existing Selman
auth failures stay UNAVAILABLE until a human repairs that profile's authentication;
credentials are never requested or copied between profiles.

CHG-022 / CTRL-HOST-007 adds one implementation-slot exception: verified
VALIDATING + BLOCKED downstream acceptance waits. It does not remove VALIDATING
from ACTIVE. The adapter reads the existing verified BLOCKED audit and owner-authored
merged WP PR. The PR assessment must contain exact single-value fields:

```
Deferred acceptance class: WAITING_DOWNSTREAM_INTEGRATED_ACCEPTANCE_EVIDENCE
Owner-executable implementation work: NONE
```

The blocker must match its audited assessment; actual squash merge, deleted branch,
post-merge main CI and unchanged canonical inputs/architecture are verified live.
The proof includes the assessment digest and is recomputed before AUTO_NEXT writes.
UNKNOWN retains the slot. Health exposes `deferred_waits`; readiness never sees a
synthetic DONE for these WPs. CHG-034 itself did not change the DONE evaluator;
the later scope-aware completion policy is recorded under CHG-081.

CHG-023 / CTRL-HOST-008: the deferred proof's canonical-scope check compares
`docs/03` and `docs/04` through `execution_queue.scope_projection` (the WP's own WBS
rows/card and its requirements' RTM rows/blocks) against `scope_projections[wp]`
pinned by `build_policy.py`, instead of whole-file blobs. Merge-time files are read
as Git blobs and verified against their SHA. Missing, unparsable, ambiguous or
changed projections deny the proof; every other pinned source keeps exact blob
equality.

CHG-024 / CTRL-HOST-009: `external_wait_proof` (installed `cap-auto-next.py`) adds the
IN_PROGRESS counterpart of the deferred proof. The verified BLOCKED audit must name
exactly one unedited owner comment with the exact fields `Canonical main revision`,
`External integration wait class` and `Owner-executable implementation work: NONE`,
matching the audited blocker, citing a canonical node of the WP's own dependency edges
at an explicit readiness level, with canonical inputs at the assessed revision equal to
the pinned policy (`check_canonical_scope`, shared with the deferred proof). The
resolver's `external_integration_wait` / `released_wait` consume only that proof;
`deferred_waits` lists both kinds with their class.

CHG-025 / CTRL-HOST-010: `external_wait_proof` tries the latest `UNCHANGED` BLOCKED
re-assertion first (`reassertion()` over `blocker_rows()`), then the VERIFIED record's own
comment. The re-assertion must reference the latest VERIFIED BLOCKED audit through
`active_blocker_audit_id`, repeat its reason, carry no `blocker`, and every row must
recompute `audit_id` (`audit_identity()`); any other later row makes the chain ambiguous
and denies the proof.

CTRL-HOST-009 compatible correction: the IN_PROGRESS transition's existing general
and heavy-Core WIP limits now use the same fresh `live_view()` released-wait proof
as queue/health. Only `execution_queue.released_wait()` returning a positive
classification removes an otherwise-counted IN_PROGRESS item. Missing, invalid,
stale, ambiguous or unavailable evidence keeps the item counted; an incomplete
view or verification exception retains the original active set. General limits,
the size-L/Core definition, readiness and lifecycle rules are unchanged. This
read-only classification does not invoke AUTO_NEXT or perform any Plane write.

CHG-030 / CTRL-HOST-014: `deferred_proof` falls back to `deferred_reassertion` only when the
original canonical-scope check fails on a changed whole-blob pinned source. The latest
`UNCHANGED` VALIDATING `BLOCKED` row must link the VERIFIED audit through
`active_blocker_audit_id`, repeat its reason and carry no blocker; its owner comment must
restate the identical blocker, `Owner-executable implementation work: NONE` and claim no
resolution, and the WP scope projection must be unchanged at the merge commit and at the
assessed revision. The proof then carries `reassertion_audit_id`, `reassertion_comment_id`
and `reassertion_digest`. No UNBLOCKED is faked and no WP is special-cased.

CHG-026 / CTRL-HOST-011: `execution_queue.candidate_window(candidates, actionable)` returns
the canonical-order prefix through the first actionable candidate (at least three). The
adapter's `owner_health` passes the preparation engine's own `classify` as `actionable`;
`prepare.py` iterates that same `health["candidates"]` window with one GitHub client per
profile. `health["actionable_next"]` names the first actionable candidate or is null.

## Automatic readiness attestation — CHG-028 / CTRL-HOST-013

For a canonical CONTRACT edge requiring CONTRACT_READY, the transition evaluator may
package an existing `evidence/readiness/<node>.json` semantic basis instead of requiring
a duplicate downstream readiness comment. The producer-authored basis is accepted only
when its merged-PR attribution and ancestry, current-main source, exact artifact/test/trace
blobs, green SHA-bound checks, policy digest inputs, producer scope projections, consumer
edge and non-null precise requirement all validate. Stability, usability, compatibility
intent and scope meaning remain owner-authored semantic fields. Missing, stale, ambiguous,
explicitly uncertified or UNKNOWN input remains UNKNOWN. Manual readiness evidence is
unchanged; an automatic UNKNOWN never writes Plane or releases work.

## Lifecycle reconciliation — CHG-031 / CHG-082

`cap-plane-reconcile <WP-ID> <MERGED|VALIDATING|DONE>` repairs a narrow mismatch where a
real merged WP's Plane state did not catch up to the currently verified facts. MERGED and
VALIDATING retain the existing behavior. Under CHG-082, DONE is available from BACKLOG or
another nonterminal state only when the same live WP-owned DONE evaluator used by
`cap-plane-transition` passes. It records the actual source state and never writes or
implies skipped intermediate events.

### CTRL-HOST-026 — Slot Release v2 diagnosis

`cap-plane-slot-release-diagnostic <profile> <canonical-WP>` is a root-owned,
GET-only diagnostic surface. It uses the installed AUTO_NEXT evaluator and
returns one redacted first-failing predicate plus bounded evidence fingerprints;
it does not write Plane, cache, audit or policy state.

- **Policy**: the generic target/source matrix is in `project_control/lifecycle_reconciliation.yaml`
  and is hash-bound in the generated policy. Each use still proves the current profile, canonical
  WP owner and Plane assignee, actual merged PR identity, complete scope, merge ancestry and
  deleted branch. Legacy per-PR entries remain only for the CHG-033 recovery compatibility path.
- **Invocation**: `CAP_PROFILE` and the sudo caller must match, exactly as the other helpers.
  Stdin carries the existing bounded envelope; MERGED takes `pr:N`, VALIDATING takes `pr:N` plus
  policy `run:N` refs, and DONE takes `pr:N` plus only evidence comments needed for the WP's own
  non-CI/owner-semantic acceptance. No URL, endpoint, body, timestamp or state list is accepted.
- **Owner queue**: a write is refused while the same owner has another READY or IN_PROGRESS item
  (an ambiguous queue needs a planning-owner decision); BACKLOG, review, merged and finished work
  is not a conflict and nothing is selected or changed. The queue is re-read immediately before
  the write, and a verified no-op is exempt.
- **Sources**: MERGED/VALIDATING reconciliation accepts READY, IN_PROGRESS, IN_REVIEW or
  MERGE_READY. DONE reconciliation accepts BACKLOG, READY, IN_PROGRESS, IN_REVIEW,
  MERGE_READY, MERGED or VALIDATING. CANCELED, DONE, and actively blocked work is denied.
  No intermediate state is written. A valid DONE reconciliation proves the exact WP PR and
  complete safe scope, deleted branch, exact merge ancestry/current main, required PR CI,
  exact-merge post-merge aggregate CI and only the WP's selected DoD plus its explicit
  non-CI/owner-semantic acceptance. Existing PR/linked evidence is reused; no separate
  transition-only owner certification or duplicate checklist is required.
- **Reused DONE records**: the merged PR body links exactly one `cap.post-merge-evidence/v1`
  and one `projectctl-gate-v1` (`done`, PASS) JSON under `evidence/<WP-ID>/`, as `repo:` or
  Markdown links. They then prove the selected DoD; verification families and owner-semantic
  items still need an owner comment at the merge SHA. The recorded `main_sha` must be the first
  parent of the PR merge commit, and the PR may only add or modify files under
  `evidence/<WP-ID>/`. With neither record linked, the owner assessment is required as before;
  a linked but stale, altered or incomplete pair is denied.
- **Proofs** (every proof starts from an invalidated adapter cache, and the same snapshot is taken
  again immediately before the write; only immutable SHA-addressed commits may stay cached): PR identity, author, base, head and merge SHA; the complete
  bounded file inventory (see below) with safe paths and WP scope; merge commit parents
  (one-parent squash, or a two-parent merge whose second parent is the PR head and whose first
  parent is an ancestor of the merge); the merge reachable from main; deleted branch. The PR's
  mutable present-day base SHA is deliberately not compared. For VALIDATING each policy run
  must be a non-PR main run at the exact merge SHA with a start time and a terminal or running
  status; queued, cancelled-before-start or wrong-revision runs do not qualify. The first
  WP-SIM-001 case additionally requires success. Observed status and conclusion are recorded
  as seen; validation having run is not acceptance.
- **Write**: durable `INTENT` audit row, GitHub recheck, one state PATCH, fresh exact readback
  of unchanged protected fields, then `VERIFIED` or `UNCONFIRMED_REQUIRES_READBACK`. A lost
  response is read back, never retried. DONE records operation `LIFECYCLE_RECONCILE_DONE`,
  `from_state`, `change_record: CHG-082` and `skipped_state_history_not_asserted`; it does not
  state that intermediate events happened. No AUTO_NEXT or preparation runs, and no other
  work or protected field is touched.
- **Shared adapter change**: `GitHub.files` now reads every page (ceiling 10 pages / 1000
  files), reconciles the count with the PR's `changed_files`, rejects duplicate, malformed,
  missing or changing inventories and proves the end with an empty terminal page. Larger PRs
  are rejected, never truncated. This also lifts the old 99-file limit for ordinary transitions.
- **Deployment**: `install_auto_next.py` (the merged-source installer with a root-only backup and
  generated rollback) also installs `cap-plane-reconcile.py`, the launcher and an exact-argv
  `/etc/sudoers.d/cap-plane-reconcile`; the policy pins the helper hash. It never installs from
  a developer checkout. Installation and each live application need separate authorization;
  offline tests never write to root, start a service or call Plane or GitHub.

### CTRL-HOST-030 — audit-backed BLOCKED projection reconciliation

`cap-plane-projection-reconcile` is a profile-scoped generic control helper.
It reads the latest identity-valid `VERIFIED BLOCKED` or `VERIFIED UNBLOCKED`
transition audit and repairs only the orthogonal Plane `BLOCKED` label. Missing,
ambiguous or lifecycle-mismatched audit evidence fails closed. The helper uses
one exact label PATCH with fresh readback, records projection evidence, and
never changes lifecycle state or Slot Release v2 evaluation.

Reconciliation is not DoR, DoD, trace or integrated-acceptance evidence and does not make
Merged equal Done.

## Deferred-acceptance recovery — CHG-033 (proposed, UNDER_REVIEW)

For a merged WP whose pull request landed as a two-parent merge, `auto_next.recovery_proof` is tried only after the legacy `deferred_proof` returns nothing and only for a case in `project_control/deferred_recovery.yaml` (policy key `deferred_recovery`, schema `cap-deferred-recovery-v1`). It reuses `reconcile.gather` for the PR, head, merge, parents, main ancestry, file inventory and runs, and requires the original VERIFIED BLOCKED audit, an UNCHANGED re-assertion (same `cap-plane-transition <WP> BLOCKED` reason, `comment:<id>` evidence) whose unedited owner comment states the exact fields listed in docs/09, the pinned canonical scope at the assessed revision and on the current main, an owner line `Platform disposition: PR <n> <merge sha>` (which supersedes the resolved decision in the historical reason), the platform owner's merged disposition (the registry entry on the current main must equal the entry at that merge, and be unexpired), and no deliverable yet from the named pending producers on the current main. `build_policy.py` pins `deferred_recovery.yaml` and `CHG-033.yaml` in the source manifest, so changing or revoking a case needs a policy refresh. It yields the same `cap-deferred-acceptance-v1` proof (plus `recovery_case`), frees the implementation slot only, and writes nothing. A failed predicate sets `deferred_recovery_denial` to a bare reason code, which `advance_owner` and `preview` return as `deferred_recovery_denials`. The installed `cap-plane-reconcile.py` is hash-pinned and loaded by `cap-auto-next.py`, so installation uses the existing installer after the reviewed source is merged; offline tests never write to root or call Plane or GitHub.

## Merged external binding waits — CHG-034 / CTRL-HOST-015

`merged_external_wait_proof` supplies the separate `cap-merged-external-wait-v1`
slot proof only for VALIDATING + BLOCKED with
WAITING_EXTERNAL_INTEGRATION_BINDINGS. CHG-022 and the IN_PROGRESS CHG-024 proof
are unchanged. No `implementation_complete` or readiness claim is made.

The pinned `project_control/merged_external_bindings.yaml` uses schema
`cap-merged-external-bindings-v1` and a `bindings` list. Every reviewed entry has
`id` (BIND-*), `producer_wp`, `producer_owner` (profile), `producer_scope` (canonical
scope projection digest), `consumer_wp`, `consumer_owner`, `consumer_scope`,
`requirement` (precise, not a placeholder), `provenance` (canonical doc paths to
SHA256 values) and `binding_paths` (concrete producer outputs still absent on main).
Canonical ownership and both scope digests are checked during policy generation
and proof evaluation. CHG-037 makes `docs/03_Requirements_Traceability_Matrix.md`
and `docs/04_Work_Breakdown_Structure.md` scope-projected sources: unrelated rows
may change without invalidating a binding, while any producer or consumer scope
change still fails its exact projection check. Other provenance documents retain
exact source-hash validation. This is a consumer-specific dependency mapping,
never a global readiness node. The initial registry is deliberately empty; adding
real mappings requires a reviewed canonical source change and refresh.

The active VERIFIED BLOCKED audit, or an intact UNCHANGED re-assertion of the
identical blocker, must cite exactly one unedited owner comment and a successful
exact-merge main `run:N`. The comment names the WP and linked evidence and states
these single fields: `Canonical main revision` (current main), `Implementation PR`
(number), `External integration wait class`, `Owner-executable implementation work:
NONE`, `Local actionable work: NONE`, `External bindings` (all approved consumer
BIND-* IDs separated by comma-space), `Blocker owner`, `External dependency` and
optional `Blocking WP`. Blocker fields must equal the verified audit. The comment
belongs to that WP PR; actual merge, deleted branch, ancestry, exact-merge CI,
consumer scope at merge/current main, producer scope, registry hash and artifacts
are proved through existing fixed GitHub GETs. Any mapped output appearing makes
the wait actionable and denies the proof. Missing/stale/UNKNOWN proof retains the
slot; new main commits require fresh accountable evidence, never automatic renewal.

No live transition, assessment or EVT-002 mapping is generated by this change.
Deployment remains the merged-source installer with policy refresh, root backup
and rollback; lifecycle application is a separate authorized operation.
