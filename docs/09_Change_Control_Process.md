# 09 — Change Control Process
## Intelligent Manufacturing Operations Platform for Critical Aerospace Components — Change Classes, ChangeRequest Governance, Freeze Rules, Evidence Staleness and Emergency Handling

| Field | Value |
|---|---|
| Document | `09_Change_Control_Process.md` |
| Status | **Draft — Derived from Approved 01/02 Baseline** (requires team ratification before first use) |
| Version | v0.1.0-draft |
| Generated | pre-implementation; original empty-registry snapshot retained historically |
| Governing doctrine | **Change Is Allowed; Silent Change Is Not.** |
| Canonical sources | 01 Items 22, 35, 40–43, 60, 63, 65, 68, 73, 79, 81–85; 02 (contract registry, reconciliation register, open decisions) |
| Upstream artifacts governed | 01, 02 and the downstream set 03 RTM · 04 WBS · 05 Dependency Graph · 06A–D Roadmaps · 07 Milestone & Release Plan · 08 DoR/DoD |
| Change classes | C0 Editorial · C1 Compatible · C2 Behavior-Affecting · C3 Protocol / Scope / Architecture |
| Review risk classes | CR-0 … CR-4 (01 Item 63), applied on top of the change class |
| Registry | `09_change/` companion files; ChangeIDs `CHG-NNN` allocated in order, never reused |
| Status of the registry today | Historical header snapshot; the live registry is `09_change/change_requests.csv` and includes approved changes through `CHG-082 / CTRL-HOST-052` |

> **CTRL-DOC-006 / CHG-014 registry delta.** The empty-registry counts in this original pre-implementation snapshot are historical. The live registry is the repository-root `09_change/change_requests.csv` with one YAML record per ChangeID. Current user policy authorizes scoped branch application; formal independent peer reviews and merge gates are not claimed complete. A record's APPROVED state does not certify VERIFIED/CLOSED change evidence or parent-WP completion.

> **Reading rule.** This process is lightweight but strict. Its purpose is not to slow the team down; it is to guarantee that after 26 weeks every difference between the approved baseline and the delivered system is visible, attributed, reviewed and — where it touches evidence — accounted for.

## CHG-080 / CTRL-DOC-010 — Approved final scope freeze

On 2026-11-04 the project owner approved `CHG-080` as a C3 / CR-4 change. The change freezes the CRB-F/CRB-M ReferencePlant (two nominal flow groupings, seven resources, eight lots and thirty-two representative components) and the R1-R4 research protocol while preserving the existing architecture, Core authority, HITL, Oracle isolation, event model and security controls. `CTRL-DOC-010` is the application control item; the machine-readable record is `09_change/CHG-080.yaml` and the registry row is in `09_change/change_requests.csv`.

The change is applied only through the affected canonical documentation/WP projections and their required trace/evidence checks. It does not authorize code, database, service, identity, broker, deployment or Demo Lab changes. HT-01 remains conditional until material/process/route sources support a mandatory operation. No public dataset is treated as matched production history, no fault injection is treated as real defect detection and no simulator result is used to claim real-factory performance.

## CHG-081 / CTRL-HOST-051 — Scope DONE evidence to owned WP acceptance

Approved project-owner decision on 2026-11-25, recorded in `09_change/CHG-081.yaml`. The WP lifecycle evaluator uses the canonical DoD references selected on that WP's card and actual merged PR/required CI/post-merge facts. It does not add all generic WP/research criteria, all later-stage HARD dependency readiness, or a blanket owner certification to every closure. A WP-owned real integration, security/contract condition, NFR measurement, reproducibility result, evidence identity binding or explicit human decision remains required. Downstream integration, capability/milestone, final research and release gates remain open at their respective owners when this WP's own delivery is complete. Product HITL, Core authority, execution authentication, safety controls and transition identity/audit protections are unchanged. This is a lifecycle evidence-applicability change; it does not itself certify or transition any WP.

## CHG-082 / CTRL-HOST-052 — Audited DONE reconciliation for historical completions

Approved project-owner decision on 2026-11-25, recorded in `09_change/CHG-082.yaml`. The existing `cap-plane-reconcile` path may record an already completed WP's current state as DONE from BACKLOG or another nonterminal state, without synthesizing intermediate lifecycle events. It uses the same live DONE evaluator as the ordinary transition, including exact merged PR/scope, current-main ancestry, branch deletion, exact-merge required CI and only that WP's applicable acceptance. Existing PR or linked evidence for the selected DoD is reused; explicit non-CI verification families and open owner-semantic requirements remain attributable and evidence-bound. No separate blanket or transition-only owner certification is required. The helper preserves profile/assignee guards, blockers and protected fields, records the real source state and skipped-history fact, writes one PATCH after a durable INTENT audit row and requires exact fresh readback. CANCELED and blocked work are excluded. This reconciliation does not itself establish capability, milestone, research or release acceptance.

---

## CHG-088 / WP-SIM-003 — Correct the DEP-048 producer START predicate

Approved project-owner decision on 2026-12-17, recorded in `09_change/CHG-088.yaml`. DEP-048 no longer requires WP-SIM-007's own ScenarioInstances, ScenarioVersion registry and SeedSet deliverables before that consumer can start. Its HARD START predicate now names the repeatable, version-preserving and seeded operational run capability that WP-SIM-003 produces and binds that capability to producer tests. The consumer's scenario catalog, SeedSet management and history export remain open deliverables. This change does not assert either WP DONE or any downstream readiness.

## CHG-089 / WP-SIM-007 + WP-ML-001 — Add explicit Simulator run and canonical-reference provenance

Approved project-owner implementation authorization on 2026-12-18, recorded in `09_change/CHG-089.yaml`. The additive `simulator.operational-history-export.v2` contract gives each seeded run a deterministic identity and binds each event to exact scenario, seed, world, simulator/config revision and simulation tick/unit. Core-owned product-family, lot, route, operation, resource and serialized-component references carry an explicit `BOUND` or `UNBOUND` state; missing source identities are never inferred from Simulator identifiers. Existing v1 exports remain supported. This contract change does not bind absent Core data, create predictive labels, expose Oracle inputs, assert model performance, or change WP/dependency lifecycle state.

Approved project-owner implementation authorization on 2026-12-18, recorded in `09_change/CHG-091.yaml`. The additive `scheduler.schedule-validation-evidence.v1` output binds the independent validator report to its exact plan, candidate, world and snapshot revision. Missing run, branch, active-schedule and content-integrity facts remain explicit and prevent a VALID result. The artifact conveys no approval or activation authority and does not change RecoveryPlan v1 or any lifecycle/readiness state.


## CHG-083 / WP-CORE-001 — World-scoped facility-state snapshot

Approved project-owner decision on 2026-12-10, recorded in `09_change/CHG-083.yaml`. The additive `core.facility-state-snapshot.v1` contract provides a provenance-bound, world/run/branch/as-of scoped operational cut for authenticated read-only Core query and rebuildable Twin projection. Core remains the canonical authority for manufacturing state; Simulator remains the authoritative producer of simulated physical execution and equipment observations. Core and Simulator revisions remain distinct and can only be combined under an explicit source binding. Unknown, unavailable, stale or incompatible state cannot be presented as complete. Existing `core.scheduling-snapshot.v1` and browser-facing facility-state v1 remain unchanged. Consumer and transport implementation, real PostgreSQL/NATS/Twin/BFF/browser acceptance, and their negative paths remain required under the named owner WPs; this change record does not claim that acceptance.

## CHG-088 / WP-SIM-003 — Correct the DEP-048 producer START predicate

Approved project-owner decision on 2026-12-17, recorded in `09_change/CHG-088.yaml`. DEP-048 no longer requires WP-SIM-007's own ScenarioInstances, ScenarioVersion registry and SeedSet deliverables before that consumer can start. Its HARD START predicate now names the repeatable, version-preserving and seeded operational run capability that WP-SIM-003 produces and binds that capability to producer tests. The consumer's scenario catalog, SeedSet management and history export remain open deliverables. This change does not assert either WP DONE or any downstream readiness.

## Table of Contents

1. Doctrine and Scope
2. Sources and Precedence
3. What Counts as a Change (Change Surface)
4. Change Classes C0–C3
5. Impact Domains
6. ChangeRequest Schema and Worked Templates
7. Review Model: Dimensions, Roles, Risk Classes
8. Change Workflow and States
9. Requirement Change Rules
10. Contract Change Rules
11. Architecture and ADR Relation
12. Milestone-Phase Change Policy
13. Freeze Rules (M6 and after)
14. Evidence Staleness and Rerun Scope
15. Emergency and Hotfix Protocol
16. Change Registry, Identity and Metrics
17. Machine-Readable Companion
18. Findings Register
19. Rejected Alternatives
20. Guide §17 Compliance Check and Audit

---

## 1. Doctrine and Scope

> **Change Is Allowed; Silent Change Is Not.**

The approved 01/02 baseline was written before implementation; reality will contradict parts of it. The failure mode this process prevents is not *changing* the baseline — it is changing behaviour while the documents, the trace registry and the evidence still describe the old behaviour. Four concrete consequences follow:

| Principle | Operational meaning | Enforcement |
|---|---|---|
| Every material change is classified | a change without a class cannot be reviewed proportionally | PR template requires a class; CI blocks a behaviour-changing PR with no declared class |
| Every material change declares impact | requirement, contract, architecture, WBS, dependency, milestone, evidence and claim impact are named, not implied | `ImpactedRequirementIDs` (or an explicit `NONE — reason`) in the PR (01 Item 83 #98–#99) |
| Every material change declares impact; human PR review is optional at normal risk and mandatory at high risk | review authority follows impact, not repository path (Item 63) | reviewer matrix §7.4; human development review is advisory; actual technical/evidence gates remain |
| Every behaviour-affecting change asks the staleness question | "which previous evidence is no longer valid?" is answered before the change is closed | §14; evidence applicability is updated in the trace registry |

| In scope | Out of scope |
|---|---|
| Deviations from approved requirements, architecture, contracts, policies, models, data, scenarios, workflows and platform composition | Ordinary implementation inside an approved requirement with no behavioural or contractual effect (still reviewed under Item 63, but no ChangeRequest) |
| Changes to any downstream artifact (03–08) that alter meaning rather than presentation | Regenerating a downstream artifact from unchanged sources (C0 by construction) |
| Research protocol, freeze and benchmark campaign changes | Experiment *execution* decisions already authorized by the frozen protocol |
| Emergency hotfixes and their reconciliation | Local developer experiments that never reach `main` |
| Scope reduction under the 07 cut policy (recorded as a change when it removes an approved capability) | Cut of cosmetic or convenience work inside an approved package |

## 2. Sources and Precedence

| Source | Contribution to this process |
|---|---|
| 00 §17 | change taxonomy C0–C3, ChangeRequest field set, freeze rules, requirement-change rules, ADR relation, evidence staleness triggers, hotfix rules |
| 01 Item 63 | review dimensions RD-1…RD-8, reviewer roles RR-1…RR-7, risk classes CR-0…CR-4, mandatory review matrix, no-self-certification rules |
| 01 Item 79 | campaign change classes C0–C3 (documentation / analysis correction / behaviour-affecting / protocol-data-final-split), campaign abort and invalidation rules, symmetric-correction rule |
| 01 Item 60 | run dispositions (METHOD_FAILURE vs INFRA_INVALID) and rerun authorization semantics |
| 01 Item 65 | feature freeze at M6, permitted and prohibited post-freeze changes, freeze-breaking fix requires reversioning |
| 01 Items 42/43 | release identity, promotion, deployment records, environment integrity — the vehicle every approved change rides on |
| 01 Item 22 | contract compatibility classes NON_BREAKING / BEHAVIORAL_CHANGE / BREAKING, consumer review obligations |
| 01 Items 35/40/41 | migration classification, Git and CI governance (protected main, required checks) |
| 01 Items 73/83 | ADR obligations and trace-registry obligations that a change must satisfy |
| 01 Items 81/82 | requirement identity rules: ID stability, supersession, retired IDs never reused |
| 02 | contract registry, reconciliation register (R-001…R-009) and open decisions (OD-*) — the architecture-side inputs a C3 change must update |

**Precedence.** 01 outranks 02; 02 outranks the downstream artifacts; this process outranks convenience. Where this document and 01 appear to differ, 01 governs and the difference is recorded in §18.

## 3. What Counts as a Change (Change Surface)

The change surface is everything whose modification can alter behaviour, meaning, obligations or evidence validity. The table names the artifact family, who owns its meaning, and the minimum class its modification usually triggers.

| Surface | Examples | Meaning owner | Usual minimum class |
|---|---|---|---|
| Requirement semantics | FR/NFR statement, class, owner, threshold | Asrın (catalogue), requirement PrimaryOwner | C3 (new ID/supersession) or C0 (editorial clarification) |
| Architecture component / boundary | ARCH-* responsibilities, service boundaries, authority placement | Asrın (application), Yavuz (platform) | C3 |
| Cross-service contract | IC-* events, commands, queries, artifact and tool schemas | canonical producer owner | C1 (NON_BREAKING) · C2 (BEHAVIORAL_CHANGE) · C3 (BREAKING after M4) |
| Domain behaviour | Core transitions, idempotency, revision rules, genealogy | Asrın | C2 or C3 |
| Authority / HITL policy | AuthorityPolicy, ActionCatalog risk classes, approval binding, expiry | Asrın (semantics), Batu (runtime) | C2 minimum, CR-3 review always |
| Simulator semantics | routing, disruption models, RNG streams, scenario definitions | Batu | C2 (C3 after scenario freeze) |
| Scheduler policy | objectives, constraints, budgets, fallback, stability metrics | Batu | C2 (C3 after policy freeze) |
| Workflow semantics | WorkflowBundle, activity boundaries, revalidation, verification | Batu | C2 |
| AI behaviour | provider/model binding, prompts, tool set, budgets, abstention rules | Asrın | C2 (C3 after BehaviorBundle freeze) |
| Retrieval configuration | CorpusVersion, RetrievalProfile, chunking, filters | Asrın | C2 (C3 after freeze) |
| Vision models and thresholds | ModelPackage, preprocessing, ThresholdPolicyVersion | Selman | C2 (C3 after model freeze) |
| Datasets and splits | DatasetVersion, SplitManifest, synthetic generator parameters | Selman (Vision), Batu (scenarios) | C2 before F1 · C3 after freeze or for FINAL splits |
| Platform composition | Compose profiles, runtime versions, resource profiles, environment manifests | Yavuz | C1 (patch) · C2 (behavioural) · C3 (topology or technology addition) |
| Infrastructure major upgrade | PostgreSQL, NATS, object store, Temporal major versions | Yavuz | PlatformChange — never triggered by application auto-CD (Item 35 #67–#68) |
| Database migration | additive, backfill, destructive | schema owner | C1 (additive) · C2 (backfill) · C3 (destructive) |
| Security configuration | identities, credentials, secrets sourcing, Keycloak policy, CI secrets | Yavuz | CR-3 review regardless of class |
| Research protocol | hypotheses, metrics, analysis plan, seeds, baselines, exclusion policy | Asrın (with lane owners) | C3 |
| Benchmark campaign | campaign manifest, lane composition, execution logic | Yavuz (execution), Asrın (protocol) | C2 or C3 (Item 79 classes) |
| Downstream artifacts 03–08 | trace mappings, work packages, dependency edges, milestone criteria, DoR/DoD rules | artifact owner | C0 (regeneration) · C1 (correction) · C2/C3 (meaning change) |
| Claims and thesis wording | RQ outcome statements, portfolio metric exports | Asrın | C3 if the claim exceeds its evidence |
## 4. Change Classes C0–C3

The project-wide taxonomy is aligned with the Item 79 campaign change classes so that a single classification serves both engineering and research governance.

| Class | Name | Definition | Behavioural semantics | Release identity | Evidence consequence | Item 79 counterpart |
|---|---|---|---|---|---|---|
| C0 | Editorial / non-semantic | typos, formatting, non-semantic documentation, diagram clarity, regenerated artifacts from unchanged sources | unchanged | no new release required | no behavioural rerun by default | C0 — Documentation Only |
| C1 | Compatible correction | bug fix that restores approved behaviour, analysis correction on unchanged raw outputs, derived implementation detail, additive migration | approved semantics preserved | new build, same behavioural identity | impact/evidence assessment required; human development review advisory; analysis corrections require a new AnalysisPackage version and symmetric recomputation | C1 — Analysis Correction |
| C2 | Behaviour-affecting | model, prompt/tool behaviour, scheduler policy, workflow semantics, authority policy, event contract behaviour, data processing | changed | **new ReleaseManifest required** | affected evidence reviewed and, where applicable, reruns executed | C2 — Behaviour-Affecting |
| C3 | Protocol / scope / final-data / fundamental architecture | requirement semantics, FINAL split or protocol, research hypothesis, canonical authority, major architecture, scope | changed at the level of what the system *is* or what is being measured | new release plus formal rebaseline of the affected baseline documents | research-integrity event: campaign version may change, disclosure required | C3 — Protocol/Data/Final-Split |

### 4.1 Classification decision procedure

```mermaid
flowchart TD
  A["Proposed change"] --> B{"Does it alter observable behaviour,<br/>contract semantics, data used for evidence,<br/>or a requirement/architecture meaning?"}
  B -- no --> C{"Does it alter any artifact meaning<br/>(including analysis outputs)?"}
  C -- no --> C0["C0 — editorial"]
  C -- "analysis or corrective only" --> C1["C1 — compatible correction"]
  B -- yes --> D{"Does it change requirement semantics,<br/>scope, canonical authority, FINAL data,<br/>research protocol or major architecture?"}
  D -- no --> C2["C2 — behaviour-affecting"]
  D -- yes --> C3["C3 — protocol / scope / architecture"]
  C1 --> E{"After M6?"}
  C2 --> E
  C3 --> E
  E -- yes --> F["Freeze-breaking path §13"]
  E -- no --> G["Normal review path §8"]
```

### 4.2 Classification rules that prevent under-classification

| Rule | Statement | Source |
|---|---|---|
| CL-01 | When in doubt between two classes, the higher class applies until actual impact/evidence supports a documented downgrade; no reviewer gate (CHG-018). | derived |
| CL-02 | A schema-compatible change can still be behaviourally breaking (e.g. `confidence` field semantics changing without a JSON shape change) — that is C2, not C0/C1. | Item 63 #83 |
| CL-03 | A "configuration only" change that alters behaviour (threshold, budget, policy value, retrieval parameter) is C2. | derived from Item 79 C2 |
| CL-04 | A fix that changes what the system does in a case it previously handled differently is C2 even when it is called a bug fix; C1 is reserved for restoring *approved* behaviour. | derived |
| CL-05 | Any touch of FINAL partitions, frozen seeds, hypotheses, primary metrics or exclusion policy is C3 regardless of size. | Item 79 #126, Item 63 CR-4 |
| CL-06 | Adding an infrastructure technology is never C1; it is C3 and requires an ADR (no application team adds infrastructure unilaterally). | Item 62 #127 |
| CL-07 | Removing or reducing an approved F0/F1 capability under schedule pressure is C3, not a planning decision. | Item 65 #76, 07 §10 |
| CL-08 | Regenerating 03–08 from unchanged upstream sources is C0; changing what they assert is at least C1. | derived |

### 4.3 Related classification systems that stack on top of the class

| System | Values | Applies to | Effect |
|---|---|---|---|
| Review risk class (Item 63) | CR-0 trivial · CR-1 subsystem-local · CR-2 cross-boundary · CR-3 critical/safety-sensitive · CR-4 research/final-evidence critical | every change | determines reviewer set and actual technical/security/evidence verification needs; review remains advisory |
| Contract compatibility (Item 22) | NON_BREAKING · BEHAVIORAL_CHANGE · BREAKING | contract changes | BEHAVIORAL_CHANGE and BREAKING require actual compatibility/consumer evidence; development review advisory |
| Migration class (Item 35) | additive · backfill · destructive | database changes | destructive migrations are CR-3 and require rollback analysis |
| Platform change (Item 35 #67–#68) | PlatformChange / maintenance | major infrastructure upgrades | never triggered by application auto-CD; separately scheduled |
| Run disposition (Item 60) | METHOD_FAILURE · INFRA_INVALID | benchmark runs affected by a change | decides whether a rerun is legitimate (§14.4) |

## 5. Impact Domains

Every ChangeRequest answers the same nine impact questions. The table gives the artifact that must be updated and the owner who confirms it.

| # | Impact domain | Question | Artifact to update | Confirming owner |
|---|---|---|---|---|
| 1 | Requirements | which FR/NFR change meaning, class, threshold or owner? | 01 Items 81/82 + 03 trace registry | requirement PrimaryOwner |
| 2 | Architecture | which ARCH-* component, boundary or authority placement changes? | 02 + ADR | Asrın (application) / Yavuz (platform) |
| 3 | Contracts | which IC-* contract changes, and is it NON_BREAKING, BEHAVIORAL_CHANGE or BREAKING? | contract registry + consumer fixtures | canonical producer owner + every consumer owner |
| 4 | Work packages and roadmaps | which WP deliverables, tasks or milestones change? | 04 + affected 06A–D | WP owner |
| 5 | Dependencies | which DEP-* edge changes kind, strength, stage, readiness or need-by? | 05 | predecessor and consumer owners |
| 6 | Milestones and release | does a milestone gate, exit criterion or release artifact change? | 07 | team |
| 7 | Evidence | which existing or planned evidence becomes stale, invalid or insufficient? | 03 evidence applicability + run registry | Yavuz (evidence) + lane owner |
| 8 | Security and authority | does the change touch identity, credentials, authority policy, oracle isolation or audit? | 02 security surfaces + negative suites | Yavuz + Asrın (CR-3 review) |
| 9 | Claims and research protocol | does any RQ/MC claim, metric, hypothesis or analysis step change? | ThesisClaimRegister + AnalysisPackage + campaign manifest | Asrın + lane owner |

### 5.1 Impact fan-out reference (generated)

Typical blast radius by surface, computed from the current downstream artifacts. Counts are the *maximum* population a change in that surface can touch, not a prediction for any single change.

| Surface | Requirements | Work packages | Verification families | Downstream dependency edges | Consumer owners |
|---|---|---|---|---|---|
| Core domain / transitions | 16 | 8 | 28 | 6 | Asrın, Batu, Selman |
| Event & contract registry | 10 | 8 | 25 | 2 | Asrın |
| Twin projection | 10 | 9 | 33 | 4 | Asrın, Batu |
| Simulator semantics | 14 | 9 | 27 | 4 | Batu |
| Vision models / observation | 16 | 19 | 32 | 3 | Asrın |
| Predictive ML | 8 | 9 | 15 | 2 | Asrın |
| RAG configuration | 10 | 9 | 18 | 3 | Asrın |
| AI orchestration / RCA | 13 | 13 | 39 | 3 | Batu |
| Scheduler policy | 15 | 13 | 25 | 2 | Batu |
| Automation / workflow | 14 | 13 | 41 | 2 | Batu |
| Authority / HITL | 10 | 10 | 26 | 2 | Batu |
| Command Center | 10 | 12 | 14 | 2 | Asrın |
| Platform / runtime | 10 | 11 | 31 | 11 | Yavuz |
| Security runtime | 10 | 11 | 23 | 3 | Batu, Yavuz |
| Research / evaluation | 10 | 12 | 27 | 4 | Yavuz |

A C2 change in any row must, at minimum, re-examine the verification families in that row; a C3 change must additionally re-examine the dependency edges and the consumer owners listed.
## 6. ChangeRequest Schema and Worked Templates

### 6.1 Field set (00 §17, mandatory for every material change)

| # | Field | Required for | Rule |
|---|---|---|---|
| 1 | ChangeID | all | `CHG-NNN`, allocated in order, never reused, never renumbered |
| 2 | Title | all | one line stating the change, not the motivation |
| 3 | Trigger | all | what surfaced the need: defect, measurement, review finding, dependency failure, red-team finding, external constraint |
| 4 | Reason | all | why the approved baseline cannot stand as written |
| 5 | Class | all | C0 / C1 / C2 / C3 plus review risk class CR-0…CR-4 |
| 6 | AffectedRequirements | C1+ | FR/NFR IDs, or `NONE — reason` |
| 7 | AffectedArchitecture | C1+ | ARCH-* IDs, deployables, or `NONE` |
| 8 | AffectedContracts | C1+ | IC-* identities with compatibility class NON_BREAKING / BEHAVIORAL_CHANGE / BREAKING |
| 9 | AffectedWorkPackagesAndRoadmaps | C1+ | WP-* IDs and the 06 roadmaps that must be regenerated |
| 10 | AffectedDependencies | C2+ | DEP-* edges whose kind, strength, stage, readiness or need-by changes |
| 11 | AffectedEvidence | C1+ | existing and planned evidence, by lane or verification family |
| 12 | EvidenceStaleness | C2+ | explicit answer to "which previous evidence is no longer valid?" (§14) |
| 13 | SecurityAuthorityImpact | all | identity, credential, authority-policy, oracle-isolation or audit impact — `NONE` must be stated, not omitted |
| 14 | Owner | all | single accountable owner (the capability owner, never "team") |
| 15 | Reviewers | all | actual risk-based approval count from01 owner policy; §7.4 routes relevant expertise |
| 16 | Decision | all | APPROVED / APPROVED_WITH_CONDITIONS / REJECTED / DEFERRED, with the deciding reviewers |
| 17 | Rollout | C1+ | how it reaches INTEGRATION/EVALUATION: release identity, migration plan, consumer sequencing |
| 18 | Rollback | C1+ | known-good release to return to, or an explicit statement that rollback is impossible and why |
| 19 | RequiredRerun | C2+ | lanes/scenarios to re-execute, with disposition handling per §14.4 |
| 20 | DocumentationUpdates | all | 01/02 edits, ADR creation or supersession, downstream regeneration (03–08), runbook updates |

### 6.2 Machine-readable template

```yaml
CHG-NNN:
  title: "<one line>"
  trigger: "<defect | measurement | review finding | dependency failure | red-team finding | external constraint>"
  reason: "<why the approved baseline cannot stand>"
  class: C0 | C1 | C2 | C3
  review_risk_class: CR-0 | CR-1 | CR-2 | CR-3 | CR-4
  raised_in: "S<n>"          # sprint window, never a calendar date
  affected_requirements: []   # FR-*/NFR-* or ["NONE — reason"]
  affected_architecture: []   # ARCH-*
  affected_contracts:
    - id: IC-XXX-NNN
      compatibility: NON_BREAKING | BEHAVIORAL_CHANGE | BREAKING
      consumers_reviewed: []
  affected_work_packages: []  # WP-*
  affected_dependencies: []   # DEP-*
  affected_evidence: []       # verification families, lanes, or run ids once they exist
  evidence_staleness:
    question_answered: true
    stale: []                 # evidence that becomes STALE
    unaffected: []            # evidence explicitly reviewed and kept CURRENT
    rerun_required: []        # lanes to re-execute
  security_authority_impact: "NONE | <description>"
  owner: "<Asrın | Selman | Batu | Yavuz>"
  reviewers: []
  decision: DRAFT | APPROVED | APPROVED_WITH_CONDITIONS | REJECTED | DEFERRED
  conditions: []
  rollout: "<release identity, migration plan, consumer sequencing>"
  rollback: "<known-good release | IMPOSSIBLE — reason>"
  required_rerun: []
  documentation_updates: []   # 01/02 sections, ADR-*, 03–08 regeneration, runbooks
  freeze_context: PRE_M6 | POST_M6_PERMITTED | POST_M6_FREEZE_BREAKING
  status: DRAFT | CLASSIFIED | IMPACT_ASSESSED | UNDER_REVIEW | APPROVED | IMPLEMENTED | VERIFIED | CLOSED | REJECTED
```

### 6.3 Worked templates (illustrative — these are not real change requests)

The three examples below show how the schema behaves at different classes. They carry the marker `EXAMPLE` and are never counted in the registry.

**EXAMPLE-C1 — compatible correction**

| Field | Value |
|---|---|
| Title | Twin freshness computation returns stale marker one revision late |
| Trigger | defect found by TEST-TWIN-FRESHNESS during S7 |
| Reason | approved behaviour (FR-TWIN-005) is not met; the fix restores approved semantics rather than changing them |
| Class / risk | C1 / CR-1 |
| Affected requirements | FR-TWIN-004, FR-TWIN-005 |
| Affected contracts | none (field semantics unchanged) |
| Affected evidence | none sealed; planned TEST-TWIN-FRESHNESS and AV-SCEN-07 cases must pass after the fix |
| Evidence staleness | no prior evidence invalidated — the change makes the system match its approved description |
| Security/authority impact | NONE |
| Owner / reviewers | Asrın / RR-1 owner reviewer + RR-3 platform reviewer (staleness surfaces in UI) |
| Rollout / rollback | normal release; rollback to previous known-good release |
| Documentation updates | none beyond the trace registry |

**EXAMPLE-C2 — behaviour-affecting change**

| Field | Value |
|---|---|
| Title | Scheduler fallback threshold changed after SP-NORMAL measurement |
| Trigger | measurement: NFR-PERF-008 misses its budget on 12% of instances in S9 |
| Reason | the approved decision budget is achievable only with an earlier fallback trigger |
| Class / risk | C2 / CR-2 (CR-3 if it touches execution eligibility) |
| Affected requirements | FR-SCH-012, NFR-PERF-008, NFR-CAP-006 |
| Affected contracts | IC-SCH-004 unchanged in shape; `fallback_reason` semantics extended → BEHAVIORAL_CHANGE, consumers (Automation, Command Center) reviewed |
| Affected dependencies | DEP edges from the Scheduler node to Automation and HITL consumers re-confirmed at their declared readiness |
| Affected evidence | scheduler component benchmark and any RQ-2 dry-run results produced before the change |
| Evidence staleness | all pre-change scheduler performance measurements become STALE; RQ-2 DEV/CAL results must be re-executed; no sealed evidence exists yet |
| Security/authority impact | NONE (execution eligibility still requires validator approval) |
| Owner / reviewers | Batu / RR-1 owner + RR-2 cross-domain (Asrın, authority path) + RR-3 platform (resource budget) |
| Rollout / rollback | new ReleaseManifest; rollback to previous release is compatible (no migration) |
| Required rerun | BENCH-PERF-SCH, BENCH-SCH-001 dry runs |
| Documentation updates | 04 WP-SCH-005 scope note, 03 View G measurement note, ADR if the fallback strategy itself changes |

**EXAMPLE-C3 — protocol / scope change**

| Field | Value |
|---|---|
| Title | RQ-1 final case count reduced from 120 to 90 after corpus availability constraint |
| Trigger | external constraint discovered during S10 corpus preparation |
| Reason | the approved FINAL_TEST case count cannot be reached with rights-clear documents |
| Class / risk | C3 / CR-4 |
| Affected requirements | FR-RAG-009, FR-EVAL-002, NFR-DATA-006 |
| Affected evidence | the entire RQ-1 lane design; statistical power of the planned comparison |
| Evidence staleness | no sealed evidence yet; the protocol itself is being changed before F3, which is the only point at which this is acceptable |
| Security/authority impact | NONE; rights/licence constraint is the trigger |
| Owner / reviewers | Asrın / RR-5 research reviewer (independent of the lane owner) + RR-6 data reviewer + team acknowledgement |
| Rollout | protocol revision recorded before ExperimentProtocolFreeze; campaign manifest updated |
| Rollback | not applicable — protocol decisions are versioned, not rolled back |
| Required rerun | none yet; if this occurred after F3 it would be a freeze-breaking change requiring campaign reversioning |
| Documentation updates | 01 Item 60/79 deviation note, 03 View H design column, 07 §9 freeze register, thesis method section |

## 7. Review Model: Dimensions, Roles, Risk Classes

Review authority follows impact, not repository path. No critical change may be authored, certified and accepted by the same person alone (Item 63).

### 7.1 Review dimensions (RD)

| ID | Dimension | Asks |
|---|---|---|
| RD-1 | Implementation correctness | does the code do what it claims, correctly? |
| RD-2 | Domain / semantic correctness | does it preserve approved manufacturing and system meaning? |
| RD-3 | Contract compatibility | what happens to every consumer of the changed contract? |
| RD-4 | Security / authority | can this widen authority, expose secrets or weaken isolation? |
| RD-5 | Runtime / operability | can it be deployed, observed, recovered and afforded on the shared host? |
| RD-6 | Data / model integrity | does it affect datasets, splits, models, provenance or leakage risk? |
| RD-7 | Research validity | does it affect protocol, metrics, baselines, seeds or claim strength? |
| RD-8 | Supply chain / licensing | does it add dependencies, images or rights obligations? |

### 7.2 Reviewer roles (RR) and who typically holds them

| ID | Role | Typical holder | Held for |
|---|---|---|---|
| RR-1 | Primary owner reviewer | capability owner | every change to their capability |
| RR-2 | Cross-domain reviewer | the consuming capability owner | cross-boundary contract and behaviour changes |
| RR-3 | Platform reviewer | Yavuz | runtime, deployment, resource, observability impact |
| RR-4 | Security / authority reviewer | Yavuz (identity/platform) with Asrın (authority semantics) | CR-3 changes |
| RR-5 | Research reviewer | Asrın, or an owner independent of the affected lane | CR-4 changes |
| RR-6 | Vision / data reviewer | Selman | dataset, split, model and provenance changes |
| RR-7 | Planning / execution reviewer | Batu | scheduler, workflow and execution-semantics changes |

One person may hold several expertise roles; all development PRs require zero approvals; actual technical acceptance evidence remains a distinct gate.

### 7.3 Review risk classes and minimum review

| Risk class | Examples | Minimum review | Self-certification |
|---|---|---|---|
| CR-0 | typos, comments, documentation wording, formatting | zero required human approvals; all development review advisory; protected main technical safeguards still apply | advisory only; no development approval mechanism |
| CR-1 | subsystem-local refactor, local serving change, local dashboard work | zero required approvals; owner expertise guides advisory review | advisory only; no development approval mechanism |
| CR-2 | Vision→AI contract, Scheduler→Core contract, Core→Twin projection, AI tool contract, RAG evidence contract, workflow↔approval contract | zero required approvals; affected-domain expertise guides advisory review | advisory only; no development approval mechanism |
| CR-3 | actual auth/authorization, protected-action authority, destructive migration, security-sensitive infrastructure/secrets, major authority-boundary changes, explicitly high-risk safety/protected execution semantics | zero required human approvals; actual security/authority/migration/static verification remains mandatory | advisory review, not a gate |
| CR-4 | research hypothesis, FINAL split, SeedSet, baseline removal, primary metric, ExperimentProtocolFreeze, AnalysisPlan, exclusion policy, final benchmark execution logic, final statistics | zero required approvals for ALL research/development PRs, including high risk | final-methodology acceptance remains at its actual gate |

### 7.4 Reviewer expertise-routing matrix (final owner policy15 October2026; all routing advisory, CHG-018)

| Change surface | Primary owner reviewer (RR-1) | Relevant cross-domain expertise | Relevant platform expertise | Usual risk class |
|---|---|---|---|---|
| Core domain, transitions, commands | Asrın | Batu (execution consumer) | Yavuz | CR-2 / CR-3 for state transitions |
| Event and contract registry | Asrın | every consumer owner | Yavuz | CR-2 |
| Twin projection and freshness | Asrın | Batu, Selman (consumers) | Yavuz | CR-2 |
| Simulator semantics and scenarios | Batu | Asrın (domain legality) | Yavuz | CR-2; CR-4 after scenario freeze |
| Vision models, thresholds, observation contract | Selman | Asrın (evidence consumer) | Yavuz | CR-2; CR-4 for splits |
| Predictive ML models and prediction contract | Asrın | Selman (data), Batu (consumer) | Yavuz | CR-2; CR-4 for FINAL partitions |
| RAG corpus and retrieval profile | Asrın | Yavuz (runtime) | Yavuz | CR-2; CR-4 after corpus freeze |
| AI orchestration, tools, behaviour bundle | Asrın | Batu (proposal consumer) | Yavuz | CR-3 (authority surface) |
| Scheduler policy, validator, budgets | Batu | Asrın (legality), Yavuz (resources) | Yavuz | CR-2; CR-3 for execution eligibility |
| Automation workflows and execution | Batu | Asrın (authority), Yavuz (Temporal runtime) | Yavuz | CR-3 |
| Authority policy, approval binding, ActionCatalog | Asrın | Batu (runtime), Yavuz (identity) | Yavuz | CR-3 always |
| Command Center surfaces | Asrın (shell) | surface owner (Selman/Batu/Yavuz) | Yavuz | CR-1 / CR-2 |
| Platform composition, CI/CD, resources | Yavuz | Asrın (application impact) | — | CR-2; CR-3 for secrets and credentials |
| Security configuration and identities | Yavuz | Asrın (authority semantics) | — | CR-3 always |
| Backup, restore, recovery tooling | Yavuz | Batu (execution impact) | — | CR-2; CR-3 for destructive operations |
| Research protocol, metrics, analysis | Asrın | lane owner + an independent owner | Yavuz (execution) | CR-4 always |
| Benchmark campaign and evidence pipeline | Yavuz | Asrın (protocol) | — | CR-4 |
## 8. Change Workflow and States

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> CLASSIFIED: class + review risk class assigned
  CLASSIFIED --> IMPACT_ASSESSED: nine impact domains answered (§5)
  IMPACT_ASSESSED --> UNDER_REVIEW: impact classified; advisory routing for all development classes (§7.4)
  UNDER_REVIEW --> APPROVED
  UNDER_REVIEW --> APPROVED_WITH_CONDITIONS
  UNDER_REVIEW --> REJECTED
  UNDER_REVIEW --> DEFERRED: valid but not now (records the decision, not silence)
  APPROVED --> IMPLEMENTED: merged to main with trace edges updated in the same PR
  APPROVED_WITH_CONDITIONS --> IMPLEMENTED
  IMPLEMENTED --> VERIFIED: release deployed and required verification/rerun executed
  VERIFIED --> CLOSED: documentation and evidence applicability updated
  REJECTED --> [*]
  DEFERRED --> DRAFT: reopened with new information
```

| State | Exit condition | Who moves it |
|---|---|---|
| DRAFT | title, trigger and reason written | raiser |
| CLASSIFIED | class C0–C3 and risk class CR-0…CR-4 assigned; CL-01 applied when uncertain | raiser + owner |
| IMPACT_ASSESSED | all nine impact domains answered, including explicit `NONE` answers | owner |
| UNDER_REVIEW | actual applicable scope/DoR/DoD and CI checks pass: all development approvals zero; actual technical/canonical failures block, advisory review states do not | reviewers |
| APPROVED | accountable decision and real evidence recorded; reviewers advisory | reviewers |
| IMPLEMENTED | merged with trace edges updated in the same PR; new ReleaseManifest for C2+ | owner |
| VERIFIED | required verification passed and required reruns executed with dispositions recorded | owner + Yavuz (evidence) |
| CLOSED | documentation updates done; evidence applicability set; registry entry final | owner |

**Timing.** No calendar SLAs are defined (no calendar exists in the sources). Review expectations are expressed in sprint terms: a CR-0/CR-1 is expected to close within the sprint it is raised; a CR-2 within the sprint or the next; CR-3/CR-4 have no time pressure at all — an unreviewed critical change simply does not merge.

## 9. Requirement Change Rules

| Situation | Rule | ID handling | Artifacts |
|---|---|---|---|
| Editorial clarification with unchanged behaviour | allowed as C0 | same RequirementID, revision incremented | 01 catalogue + 03 regeneration |
| Threshold or measurement-context correction before M6 | C2 (A1/S2/C3 NFRs) with measurement rationale | same ID, revision incremented, previous value retained in history | 01 Item 82 + 03 View G |
| Materially different behaviour | C3 | **new RequirementID preferred**, old one marked SUPERSEDED with `Supersedes`/`SupersededBy` links | 01 + 03 + affected WPs and roadmaps |
| Requirement removal | C3 | ID retired; never reused for anything else (FR-GOV-002) | 01 + 03 + acceptance denominators in 07 |
| Scope-class change (F1 → R2, R2 → F1) | C3 | same ID, ScopeClass changed with a promotion/demotion decision | 01 Item 68 + 04 + 05 (dependency strength may change) |
| Owner change | C3 (ownership is an approved decision) | same ID, PrimaryOwner changed; exactly one owner always | 01 Item 62 + 03 + 06 roadmaps |
| Rebaselining an A1 NFR that cannot be met | C3 with measured evidence attached | same ID, threshold revised, disposition recorded as REBASELINED | 01 Item 82 + 03 + 07 acceptance |

Acceptance denominators move with these changes: the M8 acceptance report counts *active* requirements, so a superseded ID leaves the denominator and its replacement enters it (03 §3).

## 10. Contract Change Rules

| Compatibility class | Definition | Class | Required actions |
|---|---|---|---|
| NON_BREAKING | additive, optional, no semantic shift for existing consumers | C1 | producer review + schema compatibility check in CI |
| BEHAVIORAL_CHANGE | shape compatible, meaning changed (e.g. `confidence` semantics) | C2 | affected-consumer review is mandatory; fixtures updated; consumer tests re-run |
| BREAKING | consumers cannot process the new form without change | C2 before M4; **C3 after M4** (exceptional, 05 DEP-RULE-16) | versioned contract, consumer sequencing plan, dual publication if needed |

| Rollout rule | Statement | Source |
|---|---|---|
| Consumer compatibility first | in risky event evolution, consumers are prepared to tolerate the new format before the producer activates it | Item 35 #69 |
| Producer activation later | the producer switches on new behaviour only after compatible consumers are deployed | Item 35 #70 |
| Dual publication is time-bounded | transitional old/new publication has an explicit end | Item 35 #71 |
| Canonical producer unchanged | a change may not move a contract to a second producer | Item 22 / 03 FR-EVT-008 |
| Fixtures move with the contract | every published fixture is updated in the same change, or consumers are working against a lie | 05 DEP-RULE-04 |

## 11. Architecture and ADR Relation

| Situation | ADR action | Change class | Note |
|---|---|---|---|
| New architectural decision | new ADR | C2/C3 depending on behaviour | Change Control does not replace the ADR; it routes and records it |
| Decision reversal | supersede the ADR, keep the original | C3 | superseded ADRs are retained, never deleted |
| Decision refinement without reversal | update the ADR with an amendment note | C1/C2 | the amendment states what changed and why |
| Adding infrastructure technology | new ADR plus platform review | C3 | no application team adds infrastructure unilaterally (Item 62 #127) |
| Architecture boundary change (authority placement, service split) | new ADR plus 02 update | C3 | requires Asrın (application) and Yavuz (platform) review |
| Backfill ADRs for existing decisions | mint ADR IDs for the 02 backfill list | C0 (documenting an existing decision) | tracked as 03 GAP-RTM-023 until done |

## 12. Milestone-Phase Change Policy

The same change is governed differently depending on when it is raised. This table is the operational join between 07 and this process.

| Phase | C0 | C1 | C2 | C3 |
|---|---|---|---|---|
| Before M3 (S1–S6) | normal | normal | normal, with contract sequencing | allowed; cheapest window for requirement/architecture correction |
| M3 → M4 (S7–S8) | normal | normal | normal | allowed, but new mandatory scope needs an explicit decision (Item 65 #76) |
| M4 → M6 (S9–S11) | normal | normal | allowed with impact review; correctness/reliability dominate | discouraged; requires rebaseline and roadmap regeneration |
| After M6 (S11 freeze → S12) | allowed | allowed for evidence-pipeline and analysis corrections | **default prohibited**; only bug/security/integrity fixes via §13 | **research-integrity event**: campaign reversioning, disclosure |
| During S12 protected window | documentation only | analysis corrections only, applied symmetrically | only if the alternative is invalid evidence; triggers rerun scope decision | campaign invalidation path (§13.4) |
| S13 (release stabilization) | normal | release-critical fixes | only release-critical, with re-verification of affected acceptance evidence | not accepted; defer to post-v1 roadmap |

## 13. Freeze Rules (M6 and after)

### 13.1 Default position

After M6 a behaviour-affecting change is **disallowed by default**. Permitted categories are correctness fixes, security fixes, benchmark-infrastructure corrections and evidence-pipeline fixes (Item 65 #98). Everything else — new AI features, extra Vision architectures, new Scheduler objectives, UI redesign, exploratory expansion — is refused (#99). Final-test tuning of any kind stops at M6 (#97).

### 13.2 Freeze-breaking change protocol

| Step | Action | Owner | Output |
|---|---|---|---|
| 1 | Classify the fix into a permitted category; anything else is refused under freeze | Asrın + affected owner | classification record |
| 2 | Formal impact review: which frozen assets, experiments and evidence are touched | affected owners + Yavuz | impact statement in the CR |
| 3 | Reversion: new artifact versions and a new ReleaseManifest — never an in-place edit of a frozen artifact | Yavuz | new release identity |
| 4 | Benchmark validity assessment: is prior evidence still comparable, or does mixing results across releases occur? | Yavuz + lane owners | validity decision |
| 5 | Rerun scope decision: which lanes re-execute, and under which disposition | lane owner | rerun list in the CR |
| 6 | Disclosure: record the deviation in the campaign manifest and in any claim wording it touches | Asrın | deviation record |

**No silent mixing of results across releases.** If part of a lane ran on release A and part on release B, either the lane is re-executed on one release or the split is disclosed as a threat to validity and the affected comparison is dropped.

### 13.3 Frozen asset change matrix

| Frozen asset | Change after M6 | Consequence |
|---|---|---|
| DatasetVersion / SplitManifest | prohibited except to correct a leakage defect | all affected lanes re-execute; RQ claims re-derived |
| ScenarioVersion / SeedSet | prohibited except to correct a scenario defect that invalidates runs | paired-seed comparisons re-executed for the affected family |
| ModelPackage (Vision, ML) | prohibited except for a serving defect that does not change outputs | output-changing fixes force Vision/ML lane reruns |
| AI BehaviorBundle / RetrievalProfile | prohibited except for a security or correctness defect | RQ-1 lane reruns; provider identity re-recorded |
| SchedulerPolicy / WorkflowDefinition | prohibited except for a safety or correctness defect | RQ-2 and automation lanes re-examined |
| AuthorityPolicy / ActionCatalog | security fixes permitted and expected | RQ-3 adversarial lane re-examined; safety gate re-verified |
| MetricDefinition / AnalysisPlan | prohibited except for a defect in the calculator | symmetric recomputation of *all* arms, never candidate-only (Item 79 #127) |
| ReleaseManifest / EnvironmentManifest / HardwareProfile | any change creates a new identity | performance and capacity evidence bound to the old identity becomes STALE |

### 13.4 Campaign abort and invalidation

The campaign pauses or invalidates on discovery of: oracle leakage, FINAL contamination, wrong provider/model, wrong release, corrupted evidence, incorrect baseline implementation, major evaluator defect, authority bypass, or cross-world contamination (Item 79). Integrity failure outranks schedule pressure (#128). An invalidated FBC-01 is marked `INVALIDATED`, retained in history (#129), and replaced by a new campaign version.
## 14. Evidence Staleness and Rerun Scope

Every C1+ change answers one question before it closes: **"which previous evidence is no longer valid?"** An unanswered staleness question is itself a process failure, independent of whether the change was correct.

### 14.1 Staleness trigger matrix (generated from 03)

| Changed artifact | Scope in the requirement catalogue | Typical trigger | Evidence that becomes STALE |
|---|---|---|---|
| Code / behaviour of a service | — | any behaviour-affecting change in the owning service | re-run the verification families of the affected requirements |
| ModelPackage (Vision or M1/M2/M3) or ThresholdPolicyVersion | 16 requirements | model retrain, promotion, threshold recalibration | Vision/ML lanes, RQ-4, any RCA evidence that consumed those outputs |
| CorpusVersion / RetrievalProfile | 7 requirements | corpus reingest, chunking change, retrieval parameter change | RQ-1 lane and retrieval ablation |
| AIBehaviorBundle / provider-model binding / tool allowlist | 7 requirements | provider switch, prompt or tool-set change, budget change | RQ-1, RQ-3, any RCA-derived evidence |
| SchedulerPolicy | 8 requirements | objective, constraint, budget or fallback change | scheduler benchmark, RQ-2 lanes, E2E matrix timing |
| WorkflowBundle / ActionCatalog | 8 requirements | workflow shape, activity boundary, action definition change | automation lane, resilience drills, RQ-3 |
| AuthorityPolicy / approval semantics | 13 requirements | policy class mapping, binding or expiry change | authority negative suite, RQ-3, AV-SCEN-04 |
| DatasetVersion / SplitManifest / SeedSet / ScenarioVersion | 20 requirements | new data, re-split, re-seed, scenario edit | every lane that consumed the artifact; paired comparisons must be fully re-executed |
| Event / command / API contract (behavioural or breaking) | 87 requirements | semantic change to a published contract | integration scenarios, E2E matrix, consumer-side verification |
| HardwareProfile / host resources | 58 requirements | host change, resource-limit change, contention | all performance, capacity and resource evidence bound to that profile |
| ReleaseManifest / EnvironmentManifest / Compose composition | 38 requirements | release identity change | everything measured on the previous identity; acceptance evidence re-bound |
| AnalysisPackage | 11 requirements | metric calculator or statistical procedure change | all derived tables and figures; recomputation must be symmetric across arms |

### 14.2 Requirement-level staleness lists (generated)

**ModelPackage (Vision or M1/M2/M3) or ThresholdPolicyVersion — 16 requirements.** FR-VIS-001, FR-VIS-002, FR-VIS-003, FR-VIS-004, FR-VIS-005, FR-VIS-006, FR-VIS-014, FR-VIS-015, FR-ML-001, FR-ML-002, FR-ML-003, FR-ML-005, FR-ML-006, FR-AI-011, NFR-PERF-009, NFR-PERF-010

**CorpusVersion / RetrievalProfile — 7 requirements.** FR-RAG-001, FR-RAG-003, FR-RAG-004, FR-RAG-005, FR-RAG-009, NFR-PERF-006, NFR-REC-009

**AIBehaviorBundle / provider-model binding / tool allowlist — 7 requirements.** FR-AI-003, FR-AI-011, FR-SEC-004, FR-SEC-005, NFR-PERF-007, NFR-SEC-009, NFR-REP-009

**SchedulerPolicy — 8 requirements.** FR-SCH-002, FR-SCH-003, FR-SCH-004, FR-SCH-009, FR-SCH-012, NFR-PERF-008, NFR-CAP-006, NFR-CAP-007

**WorkflowBundle / ActionCatalog — 8 requirements.** FR-AUTO-001, FR-AUTO-006, FR-AUTO-012, FR-AUTO-014, FR-HITL-002, NFR-PERF-011, NFR-CAP-008, NFR-REL-004

**AuthorityPolicy / approval semantics — 13 requirements.** FR-RAG-008, FR-AI-003, FR-SCH-014, FR-AUTO-004, FR-AUTO-013, FR-HITL-001, FR-HITL-002, FR-HITL-006, FR-HITL-009, FR-SEC-003, FR-SEC-009, NFR-REL-002, NFR-SEC-004

**DatasetVersion / SplitManifest / SeedSet / ScenarioVersion — 20 requirements.** FR-SIM-003, FR-SIM-004, FR-SIM-005, FR-SIM-006, FR-SIM-007, FR-SIM-008, FR-VIS-002, FR-VIS-003, FR-VIS-004, FR-VIS-011, FR-VIS-012, FR-ML-001, FR-ML-002, FR-ML-003, FR-ML-007, FR-ML-008, FR-EVAL-001, FR-EVAL-002, NFR-REP-001, NFR-DATA-002

**Event / command / API contract (behavioural or breaking) — 87 requirements.** FR-CORE-001, FR-CORE-002, FR-CORE-003, FR-CORE-004, FR-CORE-005, FR-CORE-006, FR-CORE-007, FR-CORE-008, FR-CORE-009, FR-CORE-010, FR-CORE-011, FR-CORE-012, FR-CORE-014, FR-CORE-015, FR-CORE-016, FR-SIM-002, FR-SIM-010, FR-SIM-013, FR-SIM-014, FR-TWIN-001, FR-TWIN-002, FR-TWIN-003, FR-TWIN-004, FR-TWIN-005, FR-TWIN-008, FR-TWIN-009, FR-TWIN-010, FR-EVT-001, FR-EVT-002, FR-EVT-003, FR-EVT-004, FR-EVT-005, FR-EVT-006, FR-EVT-008, FR-VIS-001, FR-VIS-007, FR-VIS-008, FR-VIS-009, FR-VIS-010, FR-VIS-016, FR-ML-004, FR-ML-005, FR-RAG-002, FR-RAG-006, FR-RAG-010, FR-AI-001, FR-AI-002, FR-AI-005, FR-AI-006, FR-AI-007, FR-AI-008, FR-AI-009, FR-AI-010, FR-AI-013, FR-SCH-001, FR-SCH-005, FR-SCH-006, FR-SCH-007, FR-SCH-008, FR-SCH-015, FR-AUTO-001, FR-AUTO-003, FR-AUTO-005, FR-AUTO-007, FR-AUTO-008, FR-AUTO-009, FR-AUTO-010, FR-AUTO-011, FR-AUTO-014, FR-HITL-003, FR-HITL-004, FR-HITL-005, FR-HITL-008, FR-UI-001, FR-UI-002, FR-UI-003, FR-UI-004, FR-UI-005, FR-UI-006, FR-UI-007, FR-UI-008, FR-UI-009, FR-UI-010, FR-PLAT-003, FR-PLAT-007, FR-SEC-007, NFR-DATA-005

**HardwareProfile / host resources — 58 requirements.** NFR-PERF-001, NFR-PERF-002, NFR-PERF-003, NFR-PERF-004, NFR-PERF-005, NFR-PERF-006, NFR-PERF-007, NFR-PERF-008, NFR-PERF-009, NFR-PERF-010, NFR-PERF-011, NFR-PERF-012, NFR-PERF-013, NFR-PERF-014, NFR-CAP-001, NFR-CAP-002, NFR-CAP-003, NFR-CAP-004, NFR-CAP-005, NFR-CAP-006, NFR-CAP-007, NFR-CAP-008, NFR-CAP-009, NFR-CAP-010, NFR-REL-003, NFR-REL-004, NFR-REL-005, NFR-REL-006, NFR-REL-007, NFR-REL-008, NFR-REL-009, NFR-REC-003, NFR-REC-004, NFR-REC-005, NFR-REC-007, NFR-REC-008, NFR-REC-009, NFR-OBS-004, NFR-OBS-008, NFR-OBS-009, NFR-REP-003, NFR-REP-008, NFR-RES-001, NFR-RES-002, NFR-RES-003, NFR-RES-004, NFR-RES-005, NFR-RES-007, NFR-RES-008, NFR-DEP-001, NFR-DEP-002, NFR-DX-001, NFR-DX-002, NFR-DX-003, NFR-DX-004, NFR-DX-005, NFR-DX-008, NFR-UX-005

**ReleaseManifest / EnvironmentManifest / Compose composition — 38 requirements.** FR-UI-009, FR-PLAT-001, FR-PLAT-002, FR-PLAT-004, FR-PLAT-005, FR-PLAT-010, FR-SEC-008, FR-EVAL-001, NFR-GOV-004, NFR-GOV-005, NFR-GOV-006, NFR-REL-003, NFR-REL-005, NFR-REL-006, NFR-REL-007, NFR-REC-004, NFR-REC-005, NFR-REC-007, NFR-SEC-006, NFR-SEC-007, NFR-SEC-008, NFR-REP-003, NFR-REP-004, NFR-REP-007, NFR-REP-008, NFR-RES-001, NFR-RES-002, NFR-RES-003, NFR-RES-004, NFR-RES-005, NFR-RES-008, NFR-DEP-001, NFR-DEP-002, NFR-DEP-003, NFR-DEP-005, NFR-DEP-006, NFR-DX-004, NFR-DX-007

**AnalysisPackage — 11 requirements.** FR-EVAL-001, FR-EVAL-002, FR-EVAL-003, FR-EVAL-004, FR-EVAL-005, FR-EVAL-006, FR-EVAL-007, FR-EVAL-008, FR-EVAL-009, FR-EVAL-010, NFR-REP-002

### 14.3 Staleness decision procedure

| Step | Question | Outcome |
|---|---|---|
| 1 | Which artifact identities changed? | list of changed identities (model, corpus, policy, dataset, contract, release, hardware, analysis) |
| 2 | Which evidence was produced against those identities? | candidate stale set, taken from the run registry and the trace registry |
| 3 | Is the change output-affecting for that evidence? | if no, record the review and keep the evidence CURRENT with a justification; if yes, mark STALE |
| 4 | Is the stale evidence sealed? | unsealed → re-execute; sealed → §13.2 freeze-breaking path with campaign validity assessment |
| 5 | Can comparisons still be made across the change? | no mixing across releases without disclosure; otherwise re-execute the whole comparison |
| 6 | Record | evidence applicability updated in the trace registry; rerun list recorded in the CR |

Documentation-only changes never stale behavioural evidence (03 §16.2). Conversely, "it was only a config value" is not a defence: configuration that changes behaviour stales evidence exactly like code.

### 14.4 Rerun scope and dispositions

| Disposition | Meaning | Rerun rule | Source |
|---|---|---|---|
| INFRA_INVALID | the run failed for infrastructure reasons unrelated to the method (host, network, runtime fault) | may be re-executed under protocol; both attempts stay in the registry | Item 60 #216, #220 |
| METHOD_FAILURE | the method itself failed on the case | **not** automatically rerun; it is a result | Item 60 #213, #219 |
| SUPERSEDED_BY_CHANGE | the run predates an approved behaviour-affecting change | re-execute on the new release; the old run is retained with a pointer to the CR | derived from Item 79 C2 |
| PROTOCOL_CHANGED | the run predates a protocol change | the lane is re-designed and re-executed; prior results are not comparable | Item 79 C3 |
| RETAINED_VALID | reviewed and confirmed unaffected | no rerun; the review is recorded so the decision is auditable | derived |

Every rerun is protocol-authorized and appears in the run registry with its reason and a `RetryOf` reference. Re-running until a better number appears is prohibited by construction: the registry keeps every attempt and the disposition register must reconcile planned against executed units.

## 15. Emergency and Hotfix Protocol

An emergency is a situation where waiting for normal review causes more damage than proceeding: the Integration environment is down in a way that blocks the team, a security exposure is live, or a benchmark window is being destroyed by a defect. Emergency handling changes the *sequence* of review, never its existence.

### 15.1 Non-negotiable rules

| Rule | Statement | Why |
|---|---|---|
| EH-1 | A hotfix goes through Git. A commit exists, on a branch, merged to `main` by the normal mechanism as soon as the emergency is contained. | an SSH manual patch is never an accepted source of truth (00 §17) |
| EH-2 | The deployed artifact is an exact, identifiable revision with a ReleaseManifest — never an edited container or a hand-patched file on the host. | deployment identity is the basis of every later attribution (01 Item 42) |
| EH-3 | Manual host intervention, if it happens at all, is logged with what was changed, by whom and at which revision, and is reconciled within the same or next sprint. | NFR-DEP-003 requires zero manual source patches on the normal path |
| EH-4 | A retroactive ChangeRequest is raised for every hotfix, with the same schema, no later than the next working session. | no silent change |
| EH-5 | Security-sensitive hotfixes still require applicable technical security/negative/rollback verification; development review advisory (CHG-018). | Item 63 #30–#31: CR-3 cannot auto-approve, and green CI does not replace review |
| EH-6 | A hotfix never bypasses authority invariants: it may not disable approval requirements, validator gates, oracle isolation or audit emission to "make things work". | these are hard invariants, not configuration |
| EH-7 | During the S12 protected benchmark window, a hotfix pauses the campaign; runs in flight are dispositioned rather than quietly completed. | Item 79 abort conditions; integrity outranks schedule |

### 15.2 Emergency sequence

```mermaid
flowchart LR
  A["Incident detected"] --> B["Contain: pause auto-deploy / pause campaign if S12"]
  B --> C["Fix on a branch, exact revision"]
  C --> D["Deploy identifiable release to INTEGRATION"]
  D --> E["Verify effect and record DeploymentRecord"]
  E --> F["Raise retroactive CHG with full schema"]
  F --> G["Post-hoc review by required reviewers (CR class unchanged)"]
  G --> H["Evidence staleness assessment §14"]
  H --> I["Reconciliation: docs, trace edges, runbook, tests that would have caught it"]
  I --> J["Close CHG or escalate to C3 rebaseline"]
```

### 15.3 Reconciliation checklist (must complete before the CR closes)

- the emergency revision is merged to `main` and is not a divergent host state
- the ReleaseManifest and DeploymentRecord for the emergency deployment exist and are linked to the CR
- any manual host action is documented and undone or normalized into configuration
- the change is classified retroactively (C0–C3) and reviewed at its true risk class
- trace edges are updated for every affected requirement
- a regression test that would have caught the defect exists, or the absence is justified in the CR
- evidence staleness is assessed and affected runs are dispositioned
- if the emergency touched authority, identity or isolation, the relevant negative suite is re-executed
- the runbook is updated so the next occurrence is not an emergency
- if the fix broke a freeze, §13.2 has been executed in full

### 15.4 What an emergency never authorizes

| Prohibited | Reason |
|---|---|
| Editing files directly on the Integration host as the durable fix | breaks reproducibility and release identity (NFR-DEP-003, NFR-REP-003) |
| Disabling authentication, approval, validator or audit to restore service | removes the product identity; these are H0 hard gates |
| Using test-auth mode in a formal environment | NFR-SEC-006 requires zero uses in formal runs |
| Quietly re-running benchmark lanes after the fix | every rerun is protocol-authorized and registered |
| Deferring the retroactive CR indefinitely | the change becomes silent, which is the one thing this process exists to prevent |
## 16. Change Registry, Identity and Metrics

| Aspect | Rule |
|---|---|
| Identity | `CHG-NNN`, allocated sequentially from 001, never reused, never renumbered; emergency changes use the same sequence (no separate namespace) |
| Storage | `09_change/change_requests.csv` plus one YAML record per change in the repository, reviewed like code |
| Linkage | every CHG links to: requirement IDs (03), work packages (04), dependency edges (05), milestone (07), ADRs, release identity and run/evidence references once they exist |
| Visibility | open CR-3/CR-4 changes are reviewed at sprint start; the registry is read during every milestone Go/No-Go (07 §12) |
| Immutability | decisions are appended, not edited; a reversal is a new CHG that supersedes the old one |
| Retention | rejected and deferred changes are retained — knowing what was refused and why is part of the record |

### 16.1 Registry status today

| Metric | Value |
|---|---|
| Total change requests | 0 — the registry is empty |
| Open by class | C0: 0 · C1: 0 · C2: 0 · C3: 0 |
| Freeze-breaking changes | 0 (M6 not reached) |
| Emergency changes | 0 |
| Evidence marked STALE by a change | 0 (no evidence exists) |
| Known pre-existing reconciliation items that will become change requests | see §18 and the inherited gaps from 03/04/05/07 |

### 16.2 Health indicators to watch once the registry is live

| Indicator | Healthy pattern | Warning pattern |
|---|---|---|
| Class distribution | mostly C0/C1 with occasional C2 | a stream of C2/C3 after M4 means the baseline was wrong or scope is drifting |
| Time to classification | same sprint | unclassified changes accumulating means the PR template is being bypassed |
| Staleness answers | every C2+ has a non-empty evidence assessment | empty assessments mean evidence validity is being assumed |
| Emergency ratio | rare, each with a completed reconciliation | repeated emergencies with open reconciliations means the platform is unstable and the process is decaying |
| Post-M6 changes | only permitted categories | any prohibited-category change after M6 is a research-integrity incident |
| Rejected/deferred entries | present and explained | an empty rejection history usually means decisions are happening outside the process |

## 17. Machine-Readable Companion

| File | Content | Rows today |
|---|---|---|
| `09_change/change_request_schema.json` | ChangeRequest JSON Schema with controlled enums and cross-field rules | — |
| `09_change/change_classes.csv` | C0–C3 with release and evidence consequences | 4 |
| `09_change/reviewer_matrix.csv` | planned expertise routing, optional for normal-risk PRs | 17 (planned; absent) |
| `09_change/staleness_triggers.csv` | changed artifact → stale evidence mapping | 11 |
| `09_change/change_requests.csv` | change decision registry; historical decisions preserved | see live CSV; CHG-017 records final review policy |
| `09_change/development_review_policy.json` | active static development PR approval policy, validated by projectctl and compiled into the host helper policy | all development 0, advisory |

Planned CI checks: `chg lint` validates every YAML record against the schema; a behaviour-changing PR without a declared class or without `ImpactedRequirementIDs` fails; an approval/reviewer quota is never evaluated; actual technical/scope/trace/evidence violations fail; a `POST_M6_FREEZE_BREAKING` record without a rerun decision fails.

## 18. Findings Register

| ID | Class | Finding | Resolution | Severity |
|---|---|---|---|---|
| CHG-GAP-01 | PROCESS_PRECONDITION | 08 DoR/DoD is the authority for readiness and completion rules; this process references DoD for "IMPLEMENTED" and "VERIFIED" states. | Closed: 08 exists and ratifies the rule sets; its §14 maps the two states narrowly — `IMPLEMENTED` = the approved change is merged/applied with its trace and release handling, `VERIFIED` = the verification and reruns required for that change succeeded with dispositions recorded. A CR may be VERIFIED while its parent work package is still VALIDATING. | INFO — closed |
| CHG-GAP-02 | INHERITED_RECONCILIATION | Known open reconciliations from upstream artifacts (contract naming GAP-RTM-009/010, ARCH registry gaps GAP-RTM-001/002/003, MC-2 owner GAP-RTM-020, hardware profiles GAP-RTM-021) will each become a ChangeRequest once work starts. | Raise them as CHG-001…CHG-00N at project start rather than discovering them mid-implementation. | MAJOR — act at S1 |
| CHG-GAP-03 | NO_TOOLING_YET | The registry, schema validation and PR template do not exist; they are delivered by WP-GOV-004 and WP-GOV-002. | Until they exist, records are maintained manually with the same schema. | INFO |
| CHG-GAP-04 | CLASSIFICATION_RISK | Under-classification (calling a C2 a C1) is the most likely failure mode, because it avoids the staleness question. | CL-01…CL-08 plus reviewer spot-checks at milestone Go/No-Go. | MAJOR |
| CHG-GAP-05 | EMERGENCY_DRILL | The emergency protocol has never been exercised; a process that is first used during a real incident usually fails. | Rehearse once during S9–S10 alongside the resilience drills. | MINOR |
| CHG-GAP-06 | NO_CALENDAR | Review expectations cannot use calendar SLAs because no calendar exists in the sources. | Sprint-relative expectations are used; revisit if the team fixes a calendar. | INFO |

## 19. Rejected Alternatives

| Alternative | Rejected because |
|---|---|
| Heavyweight CAB with scheduled approval meetings | a four-person team needs routing and records, not ceremony |
| No formal change process ("we will remember") | the entire evidence chain depends on knowing what changed and when |
| Classifying by size (lines changed) instead of impact | a one-line threshold change can invalidate an entire lane |
| Letting green CI stand in for CR-3 review | Item 63 #31 explicitly rejects this |
| A separate emergency namespace or an exemption from the schema | the schema is what makes the emergency reconcilable |
| Allowing candidate-only analysis corrections | Item 79 #127: corrections apply symmetrically to all arms |
| Deleting rejected change requests | the refusal history is part of the record |
| Reusing retired requirement IDs after removal | FR-GOV-002 forbids it; recycling IDs destroys traceability |
| Post-M6 "small" behaviour changes without impact review | this is precisely the silent change the doctrine forbids |

## 20. Guide §17 Compliance Check and Audit

| Guide §17 requirement | Status | Where |
|---|---|---|
| Doctrine "Change Is Allowed; Silent Change Is Not" | MET | §1 |
| Change classes C0–C3 aligned with Item 79 campaign classes | MET | §4 |
| ChangeRequest schema with all 20 fields | MET | §6.1–§6.2 |
| Freeze rules after M6 (default disallowed, permitted fix categories, impact review, benchmark validity, no silent mixing across releases) | MET | §13 |
| Requirement change rules (editorial vs supersession, no ID reuse) | MET | §9 |
| ADR relation (change control does not replace ADR) | MET | §11 |
| Evidence staleness question and trigger list (code, model, corpus, dataset, workflow, policy, contract, hardware, analysis package) | MET | §14 |
| Emergency/hotfix via Git, auditable, exact revision, follow-up reconciliation; SSH manual patch not a source of truth | MET | §15 |
| Lightweight but strict governance | MET — routing and records only, no standing committee | §7, §8 |

| Automated audit check | Result |
|---|---|
| A-01 every change class has a defined release and evidence consequence | PASS (4/4) |
| A-02 every schema field from 00 §17 is present | PASS (20/20) |
| A-03 every impact domain names an artifact and a confirming owner | PASS (9/9) |
| A-04 reviewer matrix covers every change surface in §3 | PASS (17 surfaces) |
| A-05 staleness triggers cover all nine trigger types named in 00 §17 | PASS (11 rows, superset) |
| A-06 no fabricated change request, decision or evidence result | PASS (registry empty; §6.3 marked EXAMPLE) |
| A-07 no calendar dates | PASS (sprint-relative only) |
| A-08 owners are drawn from the approved four | PASS |
| A-09 CR-3/CR-4 self-certification is prohibited everywhere it appears | PASS |
| A-10 requirement ID reuse is prohibited | PASS (§9) |

### 20.1 Residual limitations

- The process is unexercised; its real failure modes will surface in the first C2 change (CHG-GAP-04/05).
- Registry tooling arrives with WP-GOV-002/004; until then discipline is manual.
- The IMPLEMENTED and VERIFIED states are scoped to the change itself (08 §14); they never assert that a parent work package or capability is DONE.
- Inherited reconciliations (§18) should enter the registry at S1 rather than being rediscovered later.

---

*End of 09 — Change Control Process (Draft — Derived from Approved 01/02 Baseline).*

## Historical owner-approved review policy — 14 October2026 (superseded 15 October2026)

Historical 14 October2026 decision, superseded by the final 15 October2026 policy below: the former blanket two-review / mandatory owner-pair rules were replaced; normal-risk documentation and development PRs then required **one qualified independent approval**. Two distinct qualified independent approvals are mandatory only for actual high-risk changes: authentication/authorization, protected-action authority, destructive migrations, security-sensitive infrastructure/secrets, or major authority-boundary changes. Impact and expertise, not filenames or the C0–C3 change class alone, determine risk. CR-3 denotes these actual high-risk triggers; CR-4 retains methodological/reproducibility scrutiny but does not alone require two reviewers. An unresolved high-risk impact is not silently classified normal-risk.

Historical 14 October2026 routing (superseded below): self-approval remained prohibited. Reviewer routing selected expertise relevant to the actual change; it does not require every listed owner or make Batuhan the reviewer of every PR. For normal risk, one qualified independent reviewer may cover the relevant domains; for high risk, the two independent reviewers must cover the critical impact. Owner/context consultation and contract/evaluation/security evidence remain required where applicable, but are not extra blanket approval quotas. Existing review-role matrices are expertise-routing guidance subject to this policy, not unconditional additional approvals.

This changes no product runtime HITL, protected-command approval/binding, Core authority, Oracle isolation, security invariant or safety rule. Normal approvals still bind the exact reviewed revision. The owner explicitly authorizes the PR#4 documentation-only migration and closure after final-head CI and validation without a new review request: Ejlonn's genuine approval of219439364757473c8450959a3af06bdc237cd439 remains historical review evidence; it is **not represented as approval of the new policy commit**. This bounded owner authorization is not a general stale-approval exception or self-approval.

Historical rule: CR-3 previously required at least two relevant independent approvals and the matrices mandated owner/consumer review sets. The owner replaced those blanket requirements on14 October2026 with the actual-risk policy above. Earlier rules, decisions, failed merge-gate report and source-hashed evidence remain historical. PR#4 reconciles approved documentation within existing authority boundaries, introduces no runtime/security/destructive change and is normal-risk for this migration; the previously blanket CR-3 labels do not establish an actual high-risk trigger. Future changes must be classified on their own impact.


## Historical intermediate CHG-017 decision — 15 October 2026 (superseded by CHG-018)

Policy ID: `DEV-REVIEW-2026-10-15`; migration: `CHG-017`; companion: `09_change/development_review_policy.json`. This final project-owner decision supersedes the 14 October2026 normal-risk one-approval policy for development/GitHub PR governance only.

| Policy ID | Risk | Required independent approvals |
|---|---|---|
| DEV-REVIEW-2026-10-15 | NORMAL_RISK | 0 |
| DEV-REVIEW-2026-10-15 | HIGH_RISK | 2 |

Normal risk includes CR-0/CR-1/CR-2, ordinary implementation, docs/tooling and normal research implementation (including CR-4 without a real high-risk trigger). Human review, review requests and comments are optional and are not merge gates. No self-approval is recorded or fabricated; the author may merge after actual applicable gates pass.

High risk requires two distinct qualified independent current-head approvals covering the actual critical impact: authentication/authorization; protected-action authority; destructive schema/data migration; secrets/security-sensitive infrastructure; major authority-boundary change; explicitly high-risk safety/protected-execution semantics. Author, commit/co-authors and pairing participants do not supply independent approvals. Neither green CI, timeout nor owner override substitutes for either approval. Unassessed/conflicting high-risk impact fails closed; filenames or C0–C3 labels alone do not determine risk.

MERGE_READY requires a real canonical WP PR, non-draft/current head, required CI green, mergeability and safety against current main, scope/DoR-PR/applicable pre-merge PR DoD satisfied, and no unresolved blocking CHANGES_REQUESTED or invariant violation. A new commit, a label, reviewer absence or an owner override cannot silently clear a blocking finding. A reviewer must clear the finding with attributable resolution; ambiguous dismissal alone is insufficient. Approval count zero never means failed CI, missing evidence or an unresolved finding may be bypassed. Post-merge DoD remains post-merge.

All development review matrices/owner/consumer/research routing statements are expertise guidance for normal-risk PRs, not additional approval quotas. Independent semantic acceptance/final-protocol/freeze obligations remain at their actual acceptance gates; they do not impose a blanket GitHub approval on ordinary research implementation. Product runtime HITL, protected-action approval/binding, manufacturing authority and verification obligations are unchanged. Merged != Done; Implemented != Tested; Tested != Verified; Demoed != Accepted. Historical reviews remain bound to their real revisions; no new approval or product completion is inferred.


## Final advisory development review policy — CHG-018, 15 October 2026

Policy ID: `DEV-REVIEW-2026-10-15-FINAL`. CHG-018 explicitly supersedes CHG-017; CHG-017 and its intermediate 0/2 decision remain historical, unchanged. Active companion: `09_change/development_review_policy.json`; previous companion archived under `09_change/history/CHG-017-development_review_policy.json`.

| Policy ID | Scope | Required human approvals |
|---|---|---|
| DEV-REVIEW-2026-10-15-FINAL | ALL_DEVELOPMENT | 0 |

Every repository development PR, CR-0 through CR-4, normal/high risk, security/auth, protected-action-authority code, destructive migration, secrets/infrastructure, authority boundaries, platform, tooling, docs, product and research implementation has zero required human approvals. Review, requests, comments, suggestions and security advice are ADVISORY. No independent/qualified reviewer quota, self-approval rule, owner override, current-head approval or stale-approval mechanism governs development workflow. GitHub APPROVED, CHANGES_REQUESTED, COMMENTED and DISMISSED are not workflow, merge or DONE gates, and reviewer presence/absence never blocks progress. CODEOWNERS and supporting-reviewer metadata are advisory routing/domain context only.

IN_REVIEW means a real non-draft technically reviewable PR, not waiting for a human. MERGE_READY requires correct canonical WP/approved control scope and branch/PR/head binding, required actual CI/tests/canonical validation, mergeability/no conflict against current main, no out-of-scope changes, applicable DoR-PR/PR DoD, trace/evidence and applicable security/secret/static checks, and no real BLOCKED condition. Actual technical/canonical failures or ambiguity fail closed; a review state alone neither proves nor disproves these facts. Material revisions re-run technical checks/evidence. Rework follows actual revision/technical evidence, not approval invalidation.

MERGED requires an actual GitHub merge. VALIDATING requires actual post-merge validation started. DONE requires all applicable DoD, trace/evidence and actual successful post-merge validation; accountable owner assessment and real artifacts remain required, another person's review/confirmation does not. Development peer/methodology review is advisory even for closure; real protocol, scientific reproducibility, measured acceptance and product-authority evidence remain required. Merged != Done; Implemented != Tested; Tested != Verified; Demoed != Accepted.

This changes ONLY development/GitHub/repository governance. Product HITL, protected-action approval, AuthorityPolicy, authenticated approvers, runtime self-approval prohibition, exact proposal/plan binding and execution authorization are unchanged. Project-owner scope/cancellation decisions and real product acceptance artifacts are not GitHub review approvals and are not fabricated or waived. No Plane test mutation, merge, commit or push is authorized in this pass. Existing historical approvals remain history, never requirements for a current transition.


## CHG-019 — guarded automatic next-work planning

Explicit owner decision, 22 October 2026: `project_control/execution_preferences.yaml` defines total planning preference for 174 scheduled WPs using milestone/window, canonical task-priority class and owner roadmap order as final tie-breaker. The central AUTO_NEXT resolver may release only the first evidenced eligible BACKLOG WP to READY after VERIFIED DONE or explicit recovery, and only when no READY/active/pending WP exists. Node readiness, HARD blocking stages, accountable DoR/DoD/evidence, blockers, exact ownership/assignment and CHG-018 remain authoritative. Preference is not dependency truth, readiness or execution state. No calendar gate, cycle/assignment mutation or automatic DONE is introduced. CHG-019 records the authorized governance change.


## CHG-031 — audited lifecycle reconciliation of merged work

Proposed under project-owner approval of the reconciliation scope (24 October 2026) and its task-local exception to a separate control item; the change record `09_change/CHG-031.yaml` is UNDER_REVIEW and is neither approved nor implemented by this text. `project_control/lifecycle_reconciliation.yaml` allow-lists individual, fully bound cases in which a canonical work package's pull request really merged to main while Plane still shows a premerge state. A separate protected operation, `cap-plane-reconcile`, may record the CURRENT observed fact as MERGED, or as VALIDATING when actual started main validation runs exist at the exact merge revision, through one audited state update (operation LIFECYCLE_RECONCILE). It never asserts that skipped historical transitions occurred, never fabricates or backdates ordinary transitions, never writes DONE, never clears BLOCKED, never changes assignment or cycles and never releases other work. Ordinary transition rules, the DONE validator and Merged != Done are unchanged. Review risk C3/CR-3; CHG-018 still requires zero human approvals and all technical, security and deployment gates.

Allocation: CHG-031 is the next free identifier. CHG-029 (WP-DOC-002) and CHG-030 (CTRL-HOST-014) were allocated and merged to main while this change was in preparation, and are untouched; this record had been drafted locally under the number 030 but was never published, so it takes the next free number. Identifiers are never reused or renumbered once published. The record stays DRAFT/UNDER_REVIEW until the ordinary development gates complete; IMPLEMENTED and VERIFIED are not asserted and would apply to this change only, never to a parent work package.

## CHG-033 — deferred-acceptance recovery for a two-parent merge

Proposed under the operator's approval of the exact plan for WP-SIM-001; the change record `09_change/CHG-033.yaml` is UNDER_REVIEW and is neither approved nor implemented by this text. The installed deferred proof (CHG-022) reads an owner-authored merged WP pull request and requires a single-parent squash merge. WP-SIM-001's kernel PR 52 landed as a two-parent merge, and its VERIFIED BLOCKED audit carries no PR reference, so that proof cannot read it. `project_control/deferred_recovery.yaml` allow-lists one fully bound case, and `recovery_proof` in `tools/host/plane-transition/auto_next.py` re-proves it live under the separate schema `cap-deferred-recovery-v1`. The legacy proof is unchanged and still decides every other case.

The recovery proof binds the original VERIFIED BLOCKED audit; the reconciliation case's PR, head, merge, parents, main ancestry, complete file inventory and validating runs; a later UNCHANGED re-assertion that carries a current, unedited owner assessment with the exact fields `Recovery case`, `Original blocker audit`, `Canonical main revision`, `Deferred acceptance class`, `Owner-executable implementation work: NONE`, `Pending producers` and `Platform disposition` (which cites the merged disposition and so states that the observability decision named in the historical blocker reason is resolved); the pinned canonical inputs both at the assessed revision and on the current main; the platform owner's merged disposition, whose registry entry on the current main must equal the entry at that merge (a changed reason or status is a new decision) and be unexpired; and the absence of any deliverable from the named pending producers on the current main. The assessment records a current decision; it never asserts that the historical audit or PR text contained these fields. Release-bound identities that do not yet exist may be classified by the owner as waiting for a named producer work package; an agent cannot waive DOD-WP-11. Any failed predicate keeps the slot occupied and returns a redacted reason code.

Allocation: CHG-033 is the next free identifier (CHG-032 belongs to WP-EVT-001). The record stays DRAFT/UNDER_REVIEW until the ordinary development gates complete; IMPLEMENTED and VERIFIED are not asserted and would apply to this change only, never to a parent work package.

## CHG-037 — consolidated semantic slot release and bounded queue selection

CHG-037 / CTRL-HOST-018 supersedes and consolidates the runtime slot-accounting
behavior introduced by CHG-034, CHG-035 and CHG-036 without changing those records
or their audit history. `EXECUTION_SLOT_RELEASED` is a calculated scheduler property,
not a lifecycle state. A blocked work package releases its implementation slot when
the latest attributable owner assessment says `Local actionable work: NONE`, the
implementation is safely persisted, and the blocker has a semantic external
integration or downstream acceptance identity. Exact blocker prose, historical
reassertion continuity, unrelated later governance edits, complete binding registries
and not-yet-existing runtime paths are not hard prerequisites. Relevant scope,
acceptance or dependency changes still force reevaluation and UNKNOWN never passes.

The existing binding registry and audit history remain intact and continue to support
DONE and integration acceptance. Readiness and HARD dependency guards, exact merge CI,
Merged != DONE and all real DoD rules are unchanged. Queue selection is actionable
current work, then READY, then preparable BACKLOG; advisory health UNAVAILABLE alone
does not suppress a real CURRENT, NO_TASK or AMBIGUOUS result. This control does not
authorize lifecycle writes or implementation of a newly selected work package.

## CHG-038 — bounded pull-request CI and nonblocking full regression

CHG-038 / CTRL-HOST-019 keeps `ci-gate` and the required `projectctl` context while
making the PR lane bounded and scope-aware. Pull requests run static/canonical
validation, changed-scope focused tests and relevant regressions with explicit job,
step and command timeouts; superseded runs are canceled and failures include
diagnostics. The full `projectctl` suite moves to main, nightly and manual
full-regression execution, and remains available when a WP acceptance plan explicitly
requires it. This is a test scheduling change only: exact merge binding, UNKNOWN !=
PASS, real acceptance/DoD evidence and all protected transition rules remain intact.

## CHG-039 — mechanical runtime skeleton readiness attestation

CHG-039 / CTRL-HOST-021 extends AUTO_READINESS only for canonical `RUNTIME` dependency
edges whose required readiness is `SKELETON_READY`. The attestation is system-derived
from an immutable current-main readiness basis and producer evidence already authored
in the verified producer PR. It requires the policy-resolved producer WP and owner,
the merged producer PR and ancestor binding, an explicit consumer WP and dependency
edge, exact current blob bindings, and allow-listed mechanical runtime health/smoke
checks. Missing, stale, mismatched or UNKNOWN evidence returns UNKNOWN and never
produces an assessment.

The path does not cover CONTRACT readiness, human semantic judgment, INTEGRATION_READY,
EVALUATION_READY, milestone/freeze gates or later runtime acceptance. DEP-006 is the
bounded use case: local PostgreSQL evidence can attest `SKELETON_READY`; DEP-007 remains
an INTEGRATION-stage dependency and is not waived. No lifecycle, DoR/DoD, producer
ownership, Merged != Done or Plane transition rule is relaxed.

Allocation: CHG-039 is the next free identifier. The record remains bound to this
evaluator change only; it does not certify any WP or authorize implementation by
itself.

## CHG-041 — evidence-based generic lifecycle reconciliation

CHG-041 / CTRL-HOST-022 replaces the WP-specific lifecycle reconciliation
authorization with a generic, fail-closed evidence evaluator. A reconciliation to
MERGED or VALIDATING requires a merged pull request, the exact merge revision
reachable from current main, required CI success, and an attributable accountable
owner assessment bound to that revision. VALIDATING additionally requires successful
main validation runs at the exact merge revision. Unknown, stale, unmerged, failed,
ambiguous or scope-mismatched evidence denies the operation.

Historical reconciliation cases remain available only as inputs to the separate
CHG-033 deferred-recovery proof; they are not an authorization allow-list. The
change does not assert skipped history, waive DoR/DoD, clear blockers, write DONE,
or alter slot-release semantics. It is a C3 / CR-3 control change with zero human
development approvals under CHG-018; deployment uses the existing root-only backup,
hash-refresh and rollback procedure after merged required CI.

Allocation: CHG-041 is the canonical control record for this generic evaluator and
is approved only for the control surface described above.

## CHG-043 — historical merge-time technical acceptance for semantic Slot Release v2

CHG-043 / CTRL-HOST-023 preserves the current required technical-step policy for
current and future PRs while handling merged PRs that predate CHG-038. Their
semantic Slot Release v2 proof may use a recorded successful post-merge technical
acceptance run only when the run and jobs are bound to the exact merge SHA, the
recorded evidence is unambiguous, `ci-gate` and at least one technical job
succeeded, and the merged PR and accountable owner assessment remain valid.
Missing, failed, stale, ambiguous or wrong-SHA history fails closed. No step-name
alias, WP-specific exception, lifecycle mutation, DONE waiver or acceptance claim
is introduced.

## CHG-044 — isolated queue health-probe timeout

CHG-044 / CTRL-HOST-025 isolates the advisory queue health probe from the normal
30-second GitHub control-operation timeout. The queue passes a short, explicit
probe budget to the existing root transition helper; an unavailable or timed-out
probe remains `UNAVAILABLE` and never hides actionable work, releases a slot, or
changes a Plane lifecycle state. The existing queue JSON/read-only contract,
fail-closed UNKNOWN handling, credentials, authority boundaries and all product
semantics remain unchanged. This control does not authorize CORE-003 or any other
product WP implementation.

## CHG-047 — bounded queue health worker shutdown

CHG-047 / CTRL-HOST-027 is a compatible correction to CHG-044. The advisory
health probe keeps its four-second overall budget and one-second per-request
GitHub timeout, while propagating the remaining probe deadline to each worker
subprocess. This prevents executor cleanup from waiting through multiple
sequential `gh api` timeouts after the advisory probe has already failed closed.
Queue pacing, snapshot parallelism, GET-only behavior, JSON compatibility,
credentials, fail-closed UNKNOWN handling and all product semantics are
unchanged. The control applies only to host control-plane latency.

## CHG-048 — hard-bound all queue external reads and worker cleanup

CHG-048 / CTRL-HOST-028 is the generic continuation for the residual
boundedness defect after CHG-047. A queue invocation now has one hard read
budget covering lock acquisition, Plane snapshot HTTP reads, response-body
reads, cycle reads and advisory slot proofs. Snapshot workers are daemonized
and joined only within the remaining budget; slot proofs no longer create an
executor whose shutdown can outlive the budget. Expired or unavailable paths
fail closed and do not use stale/cache data as authoritative state. GET-only,
pacing, parallel snapshot behavior, Slot Release proof semantics, JSON output,
credentials and all product lifecycle semantics remain unchanged.

## CHG-045 — root-owned Slot Release v2 diagnostic launcher

CHG-045 / CTRL-HOST-026 adds a fixed, profile-scoped, root-owned GET-only launcher
for diagnosing Slot Release v2. It reuses the installed AUTO_NEXT source and
evaluator, reports only the first failed predicate and bounded redacted
fingerprints, and reads the installed policy/source, cache, transition audit,
accountable assessment/binding, merge/CI/provenance/scope evidence and audit
continuity. It has no lifecycle, cache, audit, policy, Plane or GitHub mutation,
no arbitrary file/command interface, and no credential output. Exact profile/WP
sudoers grants are generated from canonical policy. CORE-003 is a diagnostic
target only; no product WP scope or readiness is changed.

## CHG-046 — independent Core lifecycle producer slice

CHG-046 / CTRL-DOC-008 (C3 / CR-2) records the verified DEP-020 planning gap
correction. It adds only `WP-CORE-009` as the independent producer slice for
`DN-CORE-LIFECYCLE`: the canonical minimal lifecycle/state component, its
component tests, and the attributable `COMPONENT_READY` readiness artifact.
`WP-CORE-001` historical scope is not broadened, and `WP-CORE-002` remains the
consumer and the sole owner of legal transition semantics, including guards and
hold/release handlers. DEP-020 remains HARD / START / COMPONENT_READY and now
requires the producer implementation, green lifecycle component tests on current
main, and an exact readiness artifact binding to `WP-CORE-002`. This change
creates no implementation or readiness evidence and performs no Plane lifecycle
transition.

## Merged external integration binding slot exception — CHG-034

CHG-034 / CTRL-HOST-015 (C3 / CR-3) is authorized by the project-owner request of
25 October 2026 for this bounded implementation. It extends implementation-slot
accounting to `VALIDATING + BLOCKED + WAITING_EXTERNAL_INTEGRATION_BINDINGS`,
using a separate proof rather than reclassifying incomplete propagation as
acceptance-only. The merged PR, deleted branch, exact-merge required CI and main
run, verified blocker chain, current-main unedited owner assessment (owner work
NONE and local actionable work NONE), and identical audited/assessed blocker are
mandatory. Each missing binding requires a reviewed mapping in
`project_control/merged_external_bindings.yaml`, including canonical producer and
consumer owners/WPs, scope projection digests, a precise consumer requirement,
pinned canonical provenance and concrete producer output paths still absent on
main. An unrelated WP cannot be substituted; mappings are not readiness evidence.
The initial registry is empty and certifies no actual binding wait. A producer
output appearing, local work, stale assessment or incomplete/UNKNOWN proof retains
the slot. VALIDATING/BLOCKED visibility, DoD, DONE, dependency satisfaction,
CHG-022/024 and canonical selection rules are unchanged. No live state application
or deployment is authorized by this implementation record alone.

## CHG-049 — generic Plane WP static-drift reconciliation

CHG-049 / CTRL-PM-016 corrects the live implementation of the already approved
canonical Plane projection. Existing canonical WP identity, parent and
relationship conflicts remain fail-closed. For an owned `projectctl` issue,
canonical owner binding, labels and structured planning metadata may be repaired
through an exact allowlisted idempotent PATCH followed by a fresh read-back.
Workflow state is mutable Plane coordination state: a valid existing state is
reported as intentionally preserved and is never normalized to `BACKLOG`; only
creation of a missing issue uses the canonical initial `BACKLOG` state. Unknown
states (including state IDs that do not resolve to one canonical workflow
state), identity mismatches, control-item mismatches and relationship conflicts
still block the import. `CTRL-PM-015-PILOT-001` remains a separately validated
control item and is never deleted or counted as a canonical WP.

This is a generic C3 / CR-3 control-plane change under the zero-development-
approval policy of CHG-018. It does not authorize product implementation,
readiness evidence, dependency changes or any product lifecycle transition. Its
PR fast-scope selector routes importer changes to the importer/control-plane
regressions themselves; it does not widen or weaken the bounded 90-second gate.
The PR records `Requirements (stable IDs, or NONE — reason / control-only scope):
NONE` with that same control-plane-only rationale,
so the control-only impact is explicit to the CI trace gate.

## CHG-050 — generic Plane WP relationship-drift reconciliation

CHG-050 / CTRL-PM-017 extends the approved canonical Plane projection with a
bounded, generic repair for deterministic module and coordination-cycle
association drift. A canonical WP's current module/cycle memberships are read
from the full live Plane inventory. For a known canonical target, non-target
associations are removed through an exact allowlisted association endpoint and
the target is added when absent; an unscheduled WP has no cycle association.
Every removal or addition is followed by a fresh association read-back. No
Plane issue is deleted, no workflow state is patched, and no control-only item
is included in this repair. Unknown entities, duplicate relationship evidence,
identity/parent/state conflicts and ambiguous reads remain fail-closed.

This is a generic C3 / CR-3 control-plane change under CHG-018. It does not
authorize product implementation, readiness evidence, dependency changes or
product lifecycle transitions. `CTRL-PM-015-PILOT-001` remains preserved as a
canonical control item. The importer must report zero remaining conflicts after
reconciliation, apart from explicitly preserved valid mutable state
differences.

## CHG-051 — queue assignment-policy identity validation

CHG-051 / CTRL-HOST-029 corrects a generic queue validation mismatch exposed by
the fresh reconciled Plane catalog. CTRL-PM-009 keeps every WP's canonical
owner authoritative in metadata and the root catalog, but intentionally assigns
only the current Asrın owner in Plane (74 exact assignments); the remaining
canonical owners are validly unassigned Plane issues. Queue identity validation
therefore requires the Asrın Plane assignee only for Asrın-owned WPs and an
empty assignee list for the other canonical owners. It continues to require the
exact canonical owner metadata, known workflow state, projectctl identity and
full 180-item set equality. This is a generic policy alignment, not a WP-
specific bypass; state, selection, fail-closed and Slot Release semantics are
unchanged.

## CHG-055 — precise Core contract binding for DEP-018

CHG-055 is the product change-control record for the DEP-018 precision gap.
It makes the existing CORE-001 domain/query contract evidence attributable to
the exact WP-CORE-009 consumer requirement: immutable opaque identity/revision,
ordered re-entrant route visits, published normal/reentrant fixtures and green
producer contract tests, all bound to a current-main `CONTRACT_READY` basis.
It does not add lifecycle transition legality, migration readiness or final
integrated acceptance. WP-CORE-002 remains the sole producer of legal
transition semantics.

## CHG-056 — first telemetry warning on fresh monotonic clocks

CHG-056 / CTRL-HOST-032 is a generic C1 observability reliability correction
found while investigating PR #143. `OtlpLogHandler` previously used `0.0` as
the last-warning sentinel. On a newly booted CI runner, the monotonic clock can
be below the 60-second throttle interval, which suppressed the first collector
failure warning and caused the standard telemetry test to fail. The correction
uses an explicit unset sentinel, keeps the existing first-warning-once and
subsequent 60-second throttling behavior, and adds a fresh-clock regression
test. It has no product, lifecycle, dependency-readiness or authority impact.
Control-only PRs applying this correction must declare `NONE` with the explicit
top-level (non-bulleted) Requirements field required by TL-13.

## CHG-057 — record current-main DEP-018 readiness PASS

CHG-057 / CTRL-HOST-033 records the canonical dependency status after the
already-approved CHG-055 basis passed its current-main mechanical evaluation.
The evaluation verified the producer PR #24 merge ancestry, exact artifact and
test blobs, normal/reentrant fixtures, producer contract checks, trace coverage,
non-null precise requirement, and current-main CI. This C1 record changes only
the DEP-018 status projection from `NOT_READY` to `READY`; it adds no product
capability, does not certify PostgreSQL integration, and does not alter
WP-CORE-002 transition ownership. The status is intentionally not changed
until the exact current-main evaluation is complete.

## CHG-058 — refresh the dependency precision diagnostic baseline

CHG-058 / CTRL-HOST-034 is a generic C1 test-baseline correction required by
CHG-055. The approved DEP-018 precise requirement removes exactly one
`PRECISION_MISSING` diagnostic while preserving the dependency graph shape,
severity rules, and all other findings. The project-control regression test is
updated from 174 to 173 expected precision warnings. No product requirement,
architecture, lifecycle state, or readiness claim is introduced by this
correction.

## CHG-059 — record WP-CORE-009 COMPONENT_READY and DEP-020 binding

CHG-059 records the completed local WP-CORE-009 lifecycle component after its
implementation PR merged and exact current-main verification passed. The
artifact binds the immutable order/lot/serialized-component state models,
separate execution state, forward-only PostgreSQL migration, TEST-CORE-
LIFECYCLE, real PostgreSQL persistence evidence, and current-main CI to
DN-CORE-LIFECYCLE and DEP-020's WP-CORE-002 consumer. It does not implement or
certify WP-CORE-002 transition legality. DEP-019 remains a separate HARD /
INTEGRATION wait and is not changed by this record.

## CHG-060 — record the current-main PASS for DEP-006

CHG-060 / CTRL-HOST-035 records the exact current-main verification of the
existing `DN-PLAT-COMPOSE` runtime basis for `DEP-006`. Producer PR #53 is
merged, its merge is an ancestor of current main, the producer-authored
readiness and REAL infra-profile evidence blobs match, and the required CI
checks are successful. The change therefore projects `DEP-006` as `READY` at
`SKELETON_READY` without adding implementation or runtime claims.

This record does not promote `DEP-007`, does not claim shared-host or full
Integration readiness, and does not mark `WP-CORE-007` DONE. PostgreSQL
migration implementation and all post-merge/DoD gates remain governed by
`WP-CORE-007`.

## CHG-061 — edge-specific Core query binding for DEP-021

CHG-061 / CTRL-HOST-036 makes the existing merged `core.order-query.v1`
contract usable for the bounded initial EVT contract-registry and envelope
slices. The requirement is deliberately edge-specific: opaque entity
identity/revision semantics, ordered re-entrant route visits, normal and
reentrant fixtures, and green producer contract tests. It does not generalize
the `DEP-018` basis, promote global `DN-CORE-CONTRACTS`, or certify domain
events, the outbox, broker/transport, commands or full `DN-EVT-CONTRACTS`
readiness. The current-main evidence and exact artifact binding are recorded in
`evidence/CTRL-HOST-036/DEP-021-CURRENT-MAIN.md` and
`evidence/readiness/DN-CORE-CONTRACTS-DEP-021.json`.

## CHG-062 — bounded SchedulingSnapshot producer contract for DEP-030

CHG-062 records the minimum Core contract slice required by DEP-030 after
inspection showed that `core.order-query.v1` did not carry the exact scheduling
dimensions together. `core.scheduling-snapshot.v1` adds explicit lot route
position, current lot revision, lot-specific equipment eligibility, priority,
due date, equipment maintenance state, and immutable world/revision/freshness
metadata. It is a closed, read-only planning contract with a synthetic fixture;
it contains no Simulator Oracle state and grants no mutation or execution
authority. Twin export, Scheduler implementation and integration readiness are
not claimed. DEP-030 receives a separate current-main status projection only
after this producer change is merged and verified.

## CHG-063 — record current-main DEP-030 readiness PASS

CHG-063 / CTRL-HOST-037 records the exact current-main verification of the
bounded `core.scheduling-snapshot.v1` producer contract for DEP-030. PR #152 is
merged at the verified main SHA, required CI is green, the registry and
producer-authority binding is valid, and the contract test suite includes
negative-path rejection of omitted DEP-030 dimensions and hidden Oracle state.
The change therefore projects DEP-030 as READY at CONTRACT_READY. It does not
claim Twin export, Scheduler consumption, integration readiness or
WP-TWIN-003 completion.

## CHG-065 — bind current-main DEP-003 and DEP-105 closure predicates

CHG-065 / CTRL-HOST-039 binds two independent edge-specific readiness facts for
the S2/S3 closure pass. DEP-105 is READY at CONTRACT_READY because WP-UI-001's
merged operations-bff OpenAPI contract, overview fixture and 218-test BFF suite
are present on current main, with contract validation and Pyright passing. This
does not claim real Core/Twin integration, live Keycloak acceptance, DEP-106 or
WP-UI-002 completion.

DEP-003 is READY at SKELETON_READY because current-main `mfgctl bootstrap`
completes and `mfgctl doctor` executes with the versioned diagnostic output.
The observed Docker socket permission failure is retained as an external host
runtime blocker; it is not promoted to Compose or Integration readiness. The
two projections do not mark any work package DONE and do not alter authority
boundaries.

## CHG-052 — generic audit-backed BLOCKED projection reconciliation

CHG-052 / CTRL-HOST-030 repairs only the orthogonal Plane `BLOCKED` label when
the latest attributable transition audit is an identity-valid `VERIFIED BLOCKED`
or `VERIFIED UNBLOCKED` record for the same lifecycle state. The audit remains
the source of truth for the projection; missing, malformed, ambiguous or
state-mismatched audit evidence fails closed. The helper records its own
projection-reconciliation evidence, performs one exact label PATCH with fresh
readback, and never changes lifecycle state, clears an unresolved blocker, or
changes Slot Release v2 semantics. A valid repaired projection is then consumed
by the existing queue evaluator as a deferred wait.

## CHG-053 — restore canonical Plane owner and single-cycle projection

CHG-053 / CTRL-PM-018 restores the approved operational Plane projection after
a fresh 180-WP audit found non-Asrın owner assignments missing and the terminal
cycle rule emptying intermediate cycles. Every canonical WP is assigned to its
verified Plane owner member. Queue selection remains profile-scoped and does
not use the global assignment set as a substitute for ownership filtering.

For a scheduled WP, Plane carries exactly one cycle: the first cycle in the
canonical ordered cycle window. The full window remains in canonical metadata;
`S3–S4`, `S5–S6` and similar windows are never converted to the terminal cycle.
The five unscheduled WPs remain cycleless. This is a generic rule derived from
the historical approved single-cycle operational projection, not a WP-specific
mapping. Lifecycle state, BLOCKED labels, Slot Release proofs, modules,
milestones and control items are outside the change and must remain unchanged.

This is an approved C3 / CR-3 control-plane correction under CHG-018's zero
development-approval policy. It authorizes the merged-source deployment and
fresh audited reconciliation only; it does not authorize product WP lifecycle
transitions, CORE-009 cleanup or readiness/DONE claims.

## CHG-054 — fail-open product startability and advisory control-plane scheduling

CHG-054 / CTRL-HOST-031 is an approved C3 / CR-3 control-plane simplification
under the planning-owner decision of 27 October 2026. It changes product
implementation start authorization to `START fail-open / DONE fail-closed`.

Product implementation may start when the canonical WP resolves exactly once,
its canonical owner and scope are unambiguous, and no canonical `HARD + START`
dependency remains unresolved. Only canonical owner/scope ambiguity, an
unresolved real `HARD + START` dependency, or an unsafe/spec-conflicting
operation requiring a human decision blocks start. Queue `AMBIGUOUS`, `NO_TASK`,
`UNAVAILABLE`, missing `current_task`, Plane health/read failures, missing
READY/DoR material, preflight/cache/audit continuity, metadata reconciliation,
and Slot Release v2 proofs are advisory diagnostics and never product-start
authorization gates. HARD `INTEGRATION`, `MILESTONE_EXIT` and `FREEZE` edges
remain at their existing later-stage gates.

`projectctl startability` exposes the deterministic `cap-startability-v1`
decision. `cap-plane-queue` remains a sanitized read-only diagnostic and no
longer invokes AUTO_NEXT, GitHub evidence discovery or Slot Release proof
refresh; its status and exit result do not authorize or deny implementation.
Product transitions no longer perform WIP/Slot Release accounting or invoke
AUTO_NEXT/health/preparation after a verified lifecycle write. Preparation is
on-demand and its automatic timer is disabled by default. Historical proof,
audit, readiness, Plane cards, WBS/RTM/dependency documents and CI gates remain
available as diagnostics/evidence.

MERGE_READY and DONE remain fail-closed. MERGE_READY still requires the actual
current PR CI, scope/static/contract checks and merge correctness. DONE still
requires the exact merged SHA, required main/post-merge CI, real DoD/evidence,
applicable HARD integration/dependency acceptance, traceability and runtime or
integration verification. `UNKNOWN` is never PASS, and this change does not
start or mutate WP-CORE-009.

Queue diagnostics keep policy freshness, remote source access and an unrequested
health probe distinct. A canonical blob mismatch reports policy refresh required;
typed GitHub access/auth/timeout failures remain access failures, and a queue read
that skips the slower health probe reports `NOT_CHECKED` without a synthetic
source-unavailable blocker. `MULTIPLE_PENDING_WORK` includes the sorted pending WP
IDs in `candidate_wp_ids`. These fields remain advisory and do not alter startability.

The owner/cycle projection remains the CHG-053 projection: Asrın 74, Batuhan
32, Selman 17, Yavuz 57; 175 scheduled and 5 unscheduled WPs. Lifecycle state
is not reset. Rollback restores deployed helper source only and never replays a
stale Plane snapshot.

## CHG-066 — record current-main DEP-034 Twin skeleton readiness

CHG-066 / CTRL-HOST-040 records DEP-034 as READY at COMPONENT_READY. WP-TWIN-001
PR #111 is merged at `86781ad`, the local Twin skeleton has explicit world and
branch scope, duplicate idempotency, stale-order/gap rejection and a green
focused projector suite (7 passed) on current main. This projection only opens
the local WP-TWIN-002 start gate; it does not claim real NATS delivery,
PostgreSQL persistence, simulated-world integration or final freshness and
epistemic semantics.

## CHG-067 — refresh current-main edge evidence after closure merges

CHG-067 / CTRL-HOST-041 is a C1 mechanical evidence refresh. After the S2/S3
closure-chain merges, the exact current-main revision is rebound in the
DEP-031, DEP-003, DEP-034 and DEP-105 evidence artifacts. The bounded contract,
Twin projector, BFF/schema and test-strategy checks were re-run at that SHA.
No readiness level, work-package status, authority boundary or integration
claim changes. The Docker socket permission failure, DEP-032/033/035, DEP-004
and DEP-106 remain explicit downstream or external blockers.

## CHG-068 — bind the existing Core operational-command v1 contract to DEP-026

CHG-068 / CTRL-HOST-042 is a C1 control-plane reconciliation for DEP-026. The
existing merged `core.operational-command.v1` registry, versioned schema and
four example fixtures satisfy the edge-specific CONTRACT_READY predicate, and
the producer/consumer contract checks are green on current main. DEP-026 is
therefore projected READY. This does not claim WP-CORE-003 completion,
idempotent command execution, durable command outcomes, real database
integration, or DEP-027/DEP-028 acceptance.

## CHG-069 — bind the merged typed AI tool contract to DEP-064

CHG-069 / CTRL-HOST-043 is a C1 control-plane reconciliation for DEP-064.
The merged `ai.tool-interface.v1` registry, typed schema, four fixtures and
producer-authority registration satisfy the edge-specific CONTRACT_READY
predicate, with green producer/consumer and authority validation. DEP-064 is
therefore projected READY. This does not claim WP-AI-002 runtime clients or
enforcement, WP-AI-001 orchestration, protected-action execution, direct Core
mutation, runtime integration or DEP-076 acceptance.

## CHG-070 — bind the merged Core command contract to DEP-027

CHG-070 / CTRL-HOST-044 is a C1 control-plane reconciliation for DEP-027.
The merged `core.operational-command.v1` registry, versioned schema and four
fixtures satisfy the edge-specific CONTRACT_READY predicate, and current-main
producer/consumer contract validation is green. DEP-027 is therefore projected
READY. This does not claim WP-CORE-003 completion, command execution,
idempotent/durable outcomes, legal transition integration, real PostgreSQL
acceptance, or DEP-028 acceptance.

## CHG-072 — refresh the projectctl precision diagnostic baseline

CHG-072 / CTRL-HOST-046 is a C1 control-only housekeeping correction. The
canonical dependency graph remains unchanged; current validation produces 167
`PRECISION_MISSING` warnings after the approved edge-specific precision
bindings, while the stale regression assertion expected 173. The correction
changes only that expected diagnostic count and preserves all graph shape,
severity, readiness-incompatibility and fixture-diagnostic assertions.

## CHG-071 — introduce versioned LotHeld.v2 and bind the Core outbox slice

CHG-071 / CTRL-HOST-045 is the approved C2/CR-2 change for the WP-CORE-005
recovery. `core.lot-held.v1` remains unchanged and active; the new
`core.lot-held.v2` explicitly carries the existing `PlaceLotOnHold.hold_reason`
text semantics, including reasons containing whitespace. The compatibility
detector now verifies the valid const-only and `$id` forms used by the existing
v1 schema, while major-version breaking changes remain fail-closed unless the
version policy permits them. The owner-local PostgreSQL mutation/outbox and
rollback evidence is separate from NATS publication, downstream consumer
adoption and cross-boundary integration acceptance.

## CHG-073 — bind the verified owner-local Core outbox slice to DEP-022

CHG-073 / CTRL-HOST-047 is a C1 control-plane reconciliation for DEP-022.
The merged WP-CORE-005 implementation and exact real PostgreSQL 18 evidence
bind the lifecycle-to-outbox owner-local predicate at COMPONENT_READY. The
precise predicate includes accepted mutation, revision/idempotency outcome,
per-lot event sequencing, LotHeld.v2 emission, replay/conflict handling and
rollback on constraint failure. LotHeld.v1 remains unchanged.

This projection does not claim NATS publication, relay delivery, downstream
consumer adoption, effect verification, DEP-023, DEP-024, DEP-025, global
DN-CORE-OUTBOX INTEGRATION_READY or WP-CORE-005 DONE.

## CHG-074 — bind the bounded Core event-contract slice to DEP-023

CHG-074 / CTRL-HOST-048 is a C1 control-plane reconciliation for DEP-023.
The current-main event-envelope contract, Core LotHeld.v1/v2 and
LotDispatchAuthorized.v1 schemas/fixtures, explicit registry declarations and
producer/consumer boundary tests satisfy the bounded initial contract predicate
at CONTRACT_READY. LotHeld.v1 remains unchanged and v2 remains explicitly
versioned.

This projection does not claim global DN-EVT-CONTRACTS completeness, broker or
NATS/JetStream delivery, ACL installation, downstream adoption, event-spine
integration, DEP-024, DEP-025 or any work-package DONE state.

## CHG-075 — refresh the projectctl precision baseline after DEP-023

CHG-075 / CTRL-HOST-049 is a C1 control-only housekeeping correction. The
approved DEP-023 precise requirement removes one `PRECISION_MISSING` diagnostic,
so the deterministic projectctl baseline is now 165 instead of 166. Graph
shape, severity and diagnostic identity assertions remain unchanged; no product
readiness or lifecycle state is changed.

## CHG-078 — publish the Core lot operational-semantics contract and bind it to DEP-038

## CHG-096 — define the Approval Center BFF query and decision contracts

The approved WP-UI-006 contract adds authenticated, no-store approval list and
detail queries plus a CSRF-protected decision-intent route. Query responses
preserve the exact proposal and optional recovery-plan binding, expected
revision, risk, policy version, freshness, expiry, consequence context and audit
records. The BFF derives actor identity from its validated session and delegates
decisions to the owning authority. That authority must recheck exact binding,
revision, expiry, freshness, policy, role/quorum, dual approval and
non-self-approval. A decision receipt records approval intent only; it cannot
claim protected execution or canonical state change. Missing or invalid
authority data fails closed. DEP-108 real Keycloak integration remains a later
integration gate, and this change does not establish WP DONE.

CHG-078 / CTRL-HOST-050 is a C1 additive Core contract and edge reconciliation
for DEP-038. The merged WP-CORE-002/004 hold, re-entrant execution and rework
semantics had no versioned consumer-facing schema or fixture, and PR existence
alone is not readiness. The change adds the read-only
`core.lot-operational-semantics.v1` registry declaration, schema, two synthetic
fixtures and producer tests bound to the merged Core guards, and records DEP-038
READY at CONTRACT_READY. It does not claim rework execution, transition
commands, route position, persistence, Simulator-side fixture review,
DEP-037/DEP-039 or any work-package DONE state.

## CHG-085 — Apply NFR measurement DoD and define UI state-visibility measurement

Approved project-owner decision on 2026-12-10, recorded in
`09_change/CHG-085.yaml`. WP-UI-002 explicitly includes DOD-WP-08 because
NFR-PERF-005 is allocated to it. The benchmark boundary is Twin snapshot current
to the updated state appearing in the primary Command Center view, with p95
≤3 seconds on the environment/network profile accepted by WP-PLAT-005. A
reproducible fixture-backed browser harness records this observation, but cannot
satisfy accepted measurement until that profile is available and used.

## CHG-086 — classify DispatchLot v1 with exact guarded-automation conditions

CHG-086 / WP-SEC-003 is the approved C2 / CR-2 change for the exact
`DispatchLot@v1` ActionCatalog binding. Its default is `UNCLASSIFIED` and
`DENIED`; only `ROUTINE_ACTIVE_VALIDATED_SCHEDULE` can receive L2
`AUTO_ALLOWED` after deterministic checks of authenticated actor/service,
exact `core.lot.dispatch` permission, active validated schedule and revision,
fresh expected lot revision, primary WorldID, lifecycle and execution state,
holds, route operation, resources, policy and idempotency pass. Caller-supplied
permission strings, wildcards, AI execution and demo permission widening never
grant authority. Core's exact command permission guard remains before command
acceptance and side effects. Trusted runtime schedule and actor bindings remain
an integration requirement; this change does not claim authenticated
AV-SCEN-03/04 acceptance or WP-SEC-003 DONE.
## CHG-087 — approve the initial dense RAG embedding profile

CHG-087 / WP-RAG-002 records the owner-approved BAAI/bge-m3 model at immutable
revision `694b61558aea4ae2512ed8d0e189d5cf8adc2259`. The MIT model artifact,
verified checksums, 1024-dimensional L2-normalized CPU inference, a locked
CPU-only runtime dependency graph, bounded sequence/batch/thread configuration,
existing lexical sparse encoding and Qdrant-native RRF are bound into a
versioned RetrievalProfile. Learned sparse retrieval remains
out of scope until token mapping and profile compatibility are established.
Resource/indexing/latency measurements and DEV/CAL quality evidence remain
required; no benchmark, index-promotion or FINAL acceptance is claimed. Other
OD-RAG-02 parameters remain deferred.

## CHG-090 — govern M1 Simulator-history preparation and lineage

CHG-090 / WP-ML-001 records an additive, versioned consumer mapping from
`simulator.operational-history-export.v2` to M1 training data. It fixes a 50-tick
observed feature window and 10/30/60 microsecond simulation-tick failure horizons,
with source-run verification and DatasetVersion/ModelPackage lineage. The
development split groups complete scenario seeds into TRAIN, VALIDATION and TEST;
FINAL is not assigned and remains sealed. M1 machine identities remain explicitly
Simulator-scoped. M2/M3 remain ineligible until the corresponding Core product,
route and serialized-component/Vision identities are authoritatively bound. This
implementation records the MLflow run before packaging, binds its exact run identity
into the ModelPackage artifact reference, then logs the package, source and split
lineage, calibration-set diagnostics, and held-out TEST comparisons. VALIDATION
diagnostics share the partition used for calibration and are not unbiased performance
estimates. This change does not alter CHG-088 or CHG-089, declare DEP-048 ready,
promote a model, or claim real-factory performance.

## CHG-092 — bind Simulator training history to canonical Core identities

CHG-092 authorizes additive Core and Simulator contracts for M2/M3 data lineage.
Core gains a nullable ProductFamily reference and a versioned exact-context query
for ProductFamily, order, lot, route/visit, operation, resource and serialized
component identities with their independent revisions. Existing `core.order-query.v1`
remains unchanged. A missing ProductFamily stays null, and a consumer may bind
history only to exact references returned by Core. Simulator remains the producer
of synthetic operational history; it does not create Core identities or equate
Core and Simulator revisions. Inspection observations remain a distinct Vision
contract and must join through exact component, run and temporal provenance.

This is a contract and producer capability change only. A digest does not prove
authorization, freshness or cross-service correspondence. No production identity
is seeded or inferred, no Oracle data enters predictive features, and M2/M3 remain
ineligible until canonical source values and component-level operational/inspection
history are present. CHG-088, CHG-089 and CHG-090 are unchanged; no dependency or
WP lifecycle state is altered.

## CHG-093 — bind the exact schedule-activation service capability

CHG-093 records the project-owner-authorized `cap-automation-schedule-activation`
client binding: issuer `http://keycloak:8080/realms/cap-platform`, audience
`manufacturing-core`, exact scope `core:schedule:activate`, Core permission
`core.schedule.activate`, and `ActivateSchedule@v1` only. It remains L3
`HUMAN_REQUIRED`, PRIMARY-world only. One distinct authenticated human must hold
the canonical `MANUFACTURING_OPERATIONS` role and approve the exact proposal,
schedule revision, world, policy and expiry. The service token cannot satisfy
that approval. PR #494 declares this exact realm role and PR #502 verifies its
readback in the isolated S7 Keycloak realm. No human account is assigned that
role, so authenticated approval and activation remain unavailable until an
authorized distinct human assignment is made and read back. All other activation
evidence and runtime checks remain mandatory.

## CHG-094 — grant Simulator history read access to the Core identity snapshot

CHG-094 records the exact `cap-simulator-history` service grant: issuer
`http://keycloak:8080/realms/cap-platform`, audience `manufacturing-core`, and
scope `core:simulator-identity:read` for the read-only
`core.simulator-identity-snapshot.v1` query only. No Core mutation, Oracle
access, other query permission or wildcard scope is granted. This reuses the
additive identity contract from CHG-092; it does not create Core identities,
bind absent references, or establish M2/M3 dataset eligibility.

## CHG-097 — seed canonical identities for the isolated synthetic history scenario

CHG-097 adds a deterministic, Core-owned identity closure to the existing local
Compose demo bootstrap: one synthetic ProductFamily, order, route/visit, equipment,
lot and two SerializedComponents. The seed inserts only absent records and fails
closed if a deterministic identity already has different facts; it never rewrites
existing manufacturing state. These IDs are available to Simulator only through
the exact authenticated read-only identity snapshot authorized by CHG-094. The
seed does not manufacture Simulator/Core correspondence, create labels, expose
Oracle data, or make an export M2/M3 eligible. CHG-092 remains unchanged for all
other environments and consumers; no WP readiness or lifecycle status is altered.

## CHG-098 — generate versioned history scenarios from authenticated Core snapshots

CHG-098 adds `core-bound-history@1.0.0` to the existing v3 producer path. The
scenario builder derives exact lot, route/visit and equipment IDs from the
authenticated Core identity snapshot; it does not translate the existing `SYN-*`
scenario IDs. After constructing the immutable Simulator configuration, the
producer re-queries Core under each final deterministic run ID and refuses to
export if any canonical identity or revision changed. Each route visit uses a fixed
mean duration of 4 MICROSECOND ticks; the scenario horizon is 600 ticks, with
lot release at tick 0 and due time at tick 599. These are synthetic scenario
inputs, not observed manufacturing durations. The v1/v2/v3 schemas, Core authority,
CHG-094 read-only permission and Oracle isolation remain unchanged. The v3
artifact can remain `UNBOUND` for component-level use: no component operation or
Vision observation is inferred, and M2/M3 eligibility is not implied by this
scenario adapter.

## CHG-099 — generate component-level Simulator history from canonical Core identities

CHG-099 adds the distinct `core-bound-component-history@1.0.0` scenario. It
binds serialized components only from the authenticated Core identity snapshot
and emits one deterministic component-specific operation record for each
canonical component at each completed route visit. The scenario explicitly
assumes every component in a lot follows the lot's route sequence, encoded by
the versioned scenario family `component-follows-canonical-lot-route-v1`; this is
a synthetic assumption, not observed factory history. The existing
`core-bound-history@1.0.0` scenario and v3 history schema remain unchanged. No
Vision observation, inspection result, label, or Oracle data is synthesized, so
component operations alone do not make an M3 dataset eligible.

## CHG-100 — grant exact AI scheduling-snapshot read access to Digital Twin

CHG-100 records the project-owner-authorized inbound AI capability: the existing
`cap-platform` Keycloak issuer, client/authorized client `cap-ai-intelligence`,
audience `digital-twin-service`, and the only optional scope
`twin:scheduling-snapshot:read`. It permits only the READ_ONLY
`TwinQueryAPI.get_scheduling_snapshot_v1` operation using client credentials.
The Twin boundary must validate issuer, audience, client, exact scope, expiry,
world, freshness and source provenance. No wildcard, Twin write, Core mutation,
dispatch, approval or protected execution permission is included. Service-client
and authorization catalog updates require coordination with WP-SEC-001/WP-SEC-002
owners. This grant does not provide missing producer facts or establish DEP-067 or
WP acceptance; incomplete, stale or cross-world snapshots remain unavailable.

## CHG-103 — bind Core scheduling facts to the durable Twin snapshot producer

CHG-103 records the project-owner-approved Core-to-Twin read capability:
`cap-twin` at the canonical Keycloak issuer, audience `manufacturing-core`, and
the exact optional scope `core:scheduling-facts:read`, limited to the
READ_ONLY `getCoreSchedulingFactsV1` operation. Core accepts priority and due
date only through its typed `ProductionOrderWithSchedulingFacts` insert path;
existing unknown values remain NULL, and runtime updates or backfills are not
granted. Core supplies those explicit order values, canonical
lot/route-visit/equipment revisions, and route position facts validated against
the exact lot route. The project owner has
approved `route_visit.equipment_id` as the complete eligibility set for that
route visit; this says nothing about current equipment availability. Twin joins
these facts with its persisted Simulator-backed facility cut and committed
schedule projection. Missing values, stale sources, revision disagreement,
world mismatch or changes during reconciliation remain unavailable. Service
catalog and Keycloak changes require coordination with WP-SEC-001/WP-SEC-002
owners; this record does not itself claim that binding has been reconciled or
that WP-TWIN-003 has passed integrated acceptance.

# CHG-095 / WP-CORE-003 — Bound Core schedule activation

Approved project-owner implementation authorization on 2026-12-18, recorded in
`09_change/CHG-095.yaml`. This additive change defines the Core command and durable
active-schedule facts required for the L3 activation chain. It depends on the exact
service identity recorded by CHG-093 and preserves the independent Validator,
Automation and Twin boundaries. A valid validation artifact is not an approval or
activation grant. Activation requires a distinct authenticated human with the exact
`MANUFACTURING_OPERATIONS` role, bound to the proposal, schedule revision, world,
policy and expiry. The exact realm role is present in canonical configuration and
was read back in the isolated S7 Keycloak realm (PRs #494 and #502), but no human
account is assigned it. Live activation remains denied until an authorized,
distinct human assignment is verified and all producer facts and runtime
acceptance are complete. No substitute role is accepted and no dependency
readiness or WP completion is implied.

## CHG-084 — publish the committed MaterialHoldReleased.v1 fact through Core outbox

CHG-084 records the owner-authorized additive release event. Core emits
`production.material-hold-released` only after the named active lot-scoped hold
has been committed as RELEASED, in the same transaction as the hold mutation.
The event carries its hold/lot/revision/world identity and command, correlation,
trace and event-time provenance. Twin clears only the matching hold projection;
a mismatch requires reconciliation, and lifecycle/execution remain untouched.
This does not claim full WP-CORE-005/WP-EVT-002 acceptance until the required
PostgreSQL 18, NATS, duplicate-delivery and durable Twin integration tests pass.

## CHG-101 — add a resource-scoped read identity for trusted DispatchLot policy context

CHG-101 records the project-owner-approved dedicated read-only
`cap-automation-policy-reader` principal for Automation's existing
`TrustedDispatchPolicyContext`. It uses one focused Core dispatch-policy-facts read scope, plus separate
Scheduler dispatch-facts, independent Validator evidence and Simulator
physical-state read capabilities, each with its own resource audience. The broader
Core facility-state capability is not assigned. Automation requests and validates one audience-specific token
per producer. The immutable authority-policy artifact remains the source for
policy revision and rules, so it receives no network credential.

The grant does not enable policy context or positive dispatch by itself. Every
producer contract and server-side authorization still belongs to its canonical
owner WP and remains deny-by-default until its exact facts can be fetched and
checked for issuer, audience, client, scope, world, run, PRIMARY branch, revision,
freshness and mutual consistency. `cap-automation-dispatch` remains limited to
`core:lot:dispatch` and `DispatchLot@v1`; it receives no read or activation scope.

## CHG-102 — define immutable bound schedule approval requests

CHG-102 records the additive `automation.schedule-activation-approval-request.v1`
request shape for the existing L3 `ActivateSchedule@v1` path. It binds the exact
proposal and schedule revisions, PRIMARY world kind, run, branch, source revision
and digest, independent Validator evidence, policy revision, requester and expiry.
Only one distinct authenticated human with `MANUFACTURING_OPERATIONS` may approve;
service principals, AI identities and the requester are rejected. A material
binding change supersedes the original request while preserving its binding.

The implementation is a pure model and deterministic evaluator. It does not
create or persist a pending request, authenticate the Approval Center, assign a
role, or enable activation. Automation-owned durable workflow storage and
authenticated request/decision adapters remain required before a real pending
approval can be surfaced to a human.

## CHG-109 — keep operation identity outside Core dispatch policy facts

CHG-109 adds `core.dispatch-policy-facts.v2` for the trusted DispatchLot policy
reader. Core reports its authoritative lot revision, lifecycle state and execution state
separately, hold, route identity and revision, and active-schedule binding. Routine
dispatch context requires RELEASED or IN_PRODUCTION lifecycle and QUEUED execution. It reports no current source revision or
operation: the canonical Core model has no current-operation pointer, so deriving one
from route order or another producer would manufacture authority.

Scheduler and Simulator retain their independent operation identity and revision
facts. Automation checks Scheduler and Simulator operation identity/revision equality,
checks the Validator's operation revision against Scheduler evidence, and checks
Core's route identity/revision across all producer bindings. Core-to-Simulator lot
revision correspondence remains an explicit reference and does not equate their
independent revisions. The existing v1 contract remains unchanged. Scheduler and Validator source revisions
are checked against Core's activated source binding; Core does not claim an external
current-source revision. Authenticated runtime acceptance remains denied until the
Core v2 producer and every consumer pass exact binding, freshness and negative-path
verification.

## CHG-104 — assign serving of promoted Vision ModelPackages to WP-VIS-007

CHG-104 makes WP-VIS-007 the work package that produces DEP-060's unblock
evidence, "required Vision modes served from promoted ModelPackages". Until now,
no DN-VIS-SERVING work package delivered it. No WP, node or dependency is added,
and DEP-060 is unchanged.

The acceptance criteria AC-1 to AC-8 are recorded in `09_change/CHG-104.yaml`:

- only promoted, locked packages are loaded;
- the artifact sha256 is verified, and failure yields NOT_EVALUATED;
- every observation carries the package identity;
- served output agrees with the evaluation path;
- threshold and open-set routing are applied;
- a real-infrastructure integration test passes;
- CPU latency is recorded for WP-VIS-010;
- rollback happens through a superseding register entry.

WP-VIS-008's smoke package stays distinct from promoted models. Vision still
never mutates canonical state.

## CHG-105 — govern the WP-VDATA-005 Vision model-selection campaign

CHG-105 maps the owner's candidate list onto the 01 Vision baseline ladder.
- **Proposed-model candidates:** YOLO11 and YOLO26 n/s/m, and the original CustomDefectNet. Their size, version and resolution sweeps are the declared tuning budget of the proposed family.
- **Mandatory comparators:** ResNet18, the small CNN, U-Net, PatchCore and the OpenCV classical baselines.
- **Optional:** EfficientAD.
- **Excluded:** C++/LibTorch training, and DETR-family detectors unless every YOLO family fails.

The matrix lives in `services/vision-service/experiments/vdata005-campaign.yaml`.

Selection rules:
- Selection uses a new DEV partition (split versions @2). CALIBRATION is used for early stopping and thresholds.
- FINAL_TEST is never evaluated by the campaign. It runs in FBC-01, after F3 and F4.
- Seeds go 1 → 3 → 5, with five seeds for the final proposed model and the strongest deep baseline.
- Every run, including failed runs, is tracked in MLflow.

CHG-105 also adds WP-VIS-007 AC-9: the worker serves through per-task runtime adapters, so serving is not tied to one model family. No WP, node or dependency is added.

## CHG-108 — exact Scheduler read access to the Twin scheduling snapshot

CHG-108 records the project-owner-approved read-only service binding for
WP-SCH-002. The dedicated `cap-scheduler-candidate-reader` identity may request
only `twin:scheduling-snapshot:read` for the `digital-twin-service` audience and
may call only the existing world-scoped `TwinQueryAPI.get_scheduling_snapshot_v1`
route. Twin continues to validate the exact issuer, client, audience, scope,
expiry, world, freshness and provenance. The existing AI grant is unchanged.

This grant supplies a snapshot read only. It creates no Scheduler activation,
Validator, Core, dispatch, approval, Oracle or mutation authority. The Scheduler
must preserve the snapshot revision and freshness; run and branch correspondence
must come from independent canonical facts. Missing or stale facts remain
unavailable. Client registration, Twin allowlist integration and the Scheduler
consumer are delivered in scoped PRs and require live authenticated acceptance;
this record does not claim dependency readiness or WP DONE.
## CHG-107 — authenticated AI invocation and durable approval application boundaries

CHG-107 authorizes versioned inbound application contracts and implementations
for the existing AI and HITL components. AI callers must be authenticated by the
existing Keycloak issuer. Human ActorContext is derived only from a verified
human principal or a separately verified, audience-bound delegation assertion;
request-body identities, roles, permissions and approval claims are never trusted.
AI remains READ, SIMULATE and PROPOSE only.

The HITL service exposes immutable approval requests, human decisions and
Core-scoped verification/consumption interfaces. Automation is the only request
producer. Human identity and roles are verified at the BFF/HITL boundary; the BFF
is not the request producer. Requests bind exact proposal/action/target revisions,
WorldID, run, branch, policy, required authority/quorum, expiry and idempotency.
Decisions are append-only and replay protected. Verification, consumption, Core
execution and effect verification remain separate facts.

Browser requests enter through Operations BFF. It signs a short-lived
Ed25519 `cap.actor-context.v1` assertion only from a current server-side
Keycloak-authenticated session. The signed assertion binds subject, verified
roles, service audience, WorldID, run, branch, correlation ID, issue/expiry and
one-time jti; AI and HITL verify the BFF public key and their exact audience.
Raw Keycloak tokens and request-body identity claims are not forwarded.

Exact grants are: Operations BFF → AI Intelligence (`ai:agent-run:create`);
Operations BFF → HITL (`hitl:approval:read`, `hitl:approval:decide`);
Automation → HITL (`hitl:approval:create`); Core → HITL
(`hitl:approval:verify`, `hitl:approval:consume`). Existing
`cap-ai-intelligence` receives no HITL grant. These exact client, audience and
scope bindings must pass live identity-provider readback before acceptance.
CHG-106's Core reader boundary remains intact. The change enables independent
consumer implementation but does not declare any dependency or WP accepted.

## CHG-114 — bind authenticated Operations BFF Order Query and HTTP context propagation

CHG-114 authorizes one dedicated `cap-operations-bff` client-credentials
capability at the existing `cap-platform` issuer, audience `manufacturing-core`,
and exact `core:order-query:read` scope. Its only permitted operation is the
existing read-only `core.order-query` v1 query. It does not reuse or broaden the
AI, Twin, or Automation identities and grants no mutation, approval, dispatch,
schedule-activation, or protected-execution permission.

The BFF must validate and authorize its authenticated user session before using
this service identity. The browser never receives or forwards the service
credential. This query has no per-user Core row policy; the BFF admits only the
documented manufacturing business/read-only personas, binds the exact world,
and rejects anonymous, roleless, infrastructure-only, or spoofed actor input.
No actor or role header is treated as Core authorization evidence.

The additive internal `bff.core-order-query-context.v1` HTTP binding carries the
exact world route, BFF-generated correlation ID, optional trusted causation ID,
W3C `traceparent`, and a BFF-generated UTC source timestamp. Trace identity
remains distinct from correlation identity. Core derives the calling service
identity only from verified token claims and creates its own processing time;
source and processing timestamps are not substituted for each other. Missing,
malformed, unauthorized, or cross-world bindings fail closed.

The change is limited to WP-UI-001's BFF adapter, the existing Core Order Query
HTTP adapter, exact service-client catalog/runtime wiring, and associated tests.
Live authenticated acceptance still requires exact Keycloak readback and the
supported BFF/Core runtime. No acceptance or lifecycle completion is implied by
this approval alone.

## CHG-115 — grant cap-ai-intelligence exact read-only Core Order Query access

CHG-115 adds the existing `core:order-query:read` capability to the distinct
`cap-ai-intelligence` client at audience `manufacturing-core`. Its only permitted
operation is the existing read-only `core.order-query` v1 query. The grant adds no
route or query fields and conveys no mutation, approval, dispatch, protected
execution or wildcard authority. The BFF and AI service identities remain separate.

The grant uses the existing `cap-platform` issuer and server-side client
credentials. Exact Keycloak claims and live positive/negative requests remain
required for runtime acceptance; catalog registration alone does not establish
DEP-067 integration readiness or WP acceptance.

## CHG-118 — register a dedicated AI Core Order Query reader identity

CHG-118 authorizes the separate `cap-ai-core-reader` client-credentials
identity at the existing `cap-platform` Keycloak issuer, audience
`manufacturing-core`, and exact `core:order-query:read` scope. Its only
permitted operation is the existing read-only `core.order-query` v1 query.
The project owner explicitly selected this identity so the existing
`cap-ai-intelligence` service identity does not receive or gain an unrelated
Core permission. The AI-to-Twin grant remains governed separately by CHG-100.
This owner direction supersedes CHG-115's `cap-ai-intelligence` client binding
for this grant; the CHG-115 scope must be removed from that client's canonical
catalog entry and registered only for `cap-ai-core-reader`.

Core derives the calling service and authority only from verified issuer,
audience, authorized client and exact scope claims. Expired, malformed, wrong
issuer/audience/client/scope, unauthorized-world or otherwise invalid requests
fail closed. This grant cannot authorize Core mutations, protected execution,
approval, dispatch, schedule activation or other Core operations.

Catalog changes and client-credential provisioning require coordination with
WP-SEC-001/WP-SEC-002. Exact live Keycloak readback and authenticated AI-to-Core
runtime acceptance remain required before integration acceptance; this change
does not assert that either has occurred.

## CHG-125 — operational governance hardening and policy-sync path repair

CHG-125 hardens `cap-policy-sync.service` (`ReadWritePaths`), adds world-readable
canonical `cap-projectctl` source synchronization, passes configurable
multi-active slot limits in `cap-plane-health` and `lease.py`, allows signed
`lease_id`/`lease_generation` metadata in `transition.py` and `reconcile.py`
stdin envelopes under `sudo NOSETENV`, and distinguishes global traceability-hash
drift (`V1_DRIFT_RESOLVED_BY_V2`) in `check-done --` `shadow_v2` evaluation.

## CHG-126 — Core simulator-history lifecycle and committed dispatch read

CHG-126 resolves the identifier collision with merged CHG-124 (PR #613,
`a60076cc`) and approves a versioned, authenticated, read-only Core query for
Simulator history. Its new contract, `core.simulator-history-facts.v1`, returns
one exact Core order/lot/route revision cut, current lot lifecycle/execution/
hold facts, and the one matching committed `DispatchLot` event. It does not
return Simulator operation identity or Simulator-local revisions.

The proposed caller is the dedicated `cap-simulator-history-core-lifecycle-reader`
identity at the canonical Keycloak issuer, audience `manufacturing-core`, and
exact `core:simulator-history-lifecycle:read` scope. The existing
`cap-simulator-history` identity remains restricted to
`core.simulator-identity-snapshot.v1`. Core rejects a wrong client, extra or
missing scope, wrong world, malformed contract, stale revision, or missing,
duplicate, or contradictory dispatch fact. Run and branch are request context
only; Simulator remains the authority for physical run and branch correspondence.

This approved change covers the contract and producer implementation. Keycloak
registration, credential provisioning, exact grant readback, authenticated
runtime acceptance, and integration readiness remain pending under the
conditions above. CHG approval does not assert WP acceptance.

## CHG-127 — fail-closed lease canonical ownership path and telemetry wrapper

`CHG-127` updates `tools/host/plane-transition/lease.py` (`DEFAULT_POLICY_PATH`)
to point to the installed `/etc/cap-plane-queue/transition-policy.json` and fail
closed (`POLICY_UNAVAILABLE`) when the policy file is absent, exports
`emit_telemetry(...)` in `tools/host/plane-transition/telemetry.py` for
`LEASE_CONFLICT` and `VERIFIED` outcomes, guards `LEASE_CONFLICT` telemetry
calls in `transition.py` and `reconcile.py`, and includes `lease.py`,
`locks.py`, and `telemetry.py` in `install_auto_next.py` deployment mapping.

## CHG-128 — remove redundant wp/** and control/** push triggers in ci.yml

`CHG-128` limits `.github/workflows/ci.yml` `on.push.branches` to `[main]` so commits pushed to open `wp/**` or `control/**` PR branches trigger a single `pull_request` pipeline rather than running `ci.yml` twice.

## CHG-129 — scheduled Plane backup and isolated restore verification

`CHG-129` adds `tools/operations/plane_backup_schedule.py`, `cap-plane-backup.service`, and `cap-plane-backup.timer` to run `plane_backup.backup()` and `plane_backup.verify_restore()` daily under `cap-heavy-run` with bounded `plane-*` retention (`keep=7`), removing only ephemeral `plane-restore-verify-*` containers created during the run.

## CHG-130 — safe worktree GC and developer environment DX hardening

`CHG-130` adds `tools/operations/worktree_gc.py` (fail-closed read-only default, verifying ownership, clean status, no active process/lease/lock, and `origin/main` ancestry before non-forced removal), updates `mfgctl` venv remediation (`recommended_personal_env`) and `doctor` (`check_local_env_perms`), and updates stale `tools/projectctl/README.md` counts.

## CHG-131 — WP-OBS-001 telemetry adoption in manufacturing-simulator and scheduler-service

`CHG-131` integrates `cap_observability` structured `cap.log/v1` logging, `cap.health/v1` health reports, OpenTelemetry tracing/metrics, and secret redaction into `services/manufacturing-simulator` and `services/scheduler-service` and promotes both entries in `infra/observability/coverage.json` from expired `PENDING` exemptions to `ADOPTED`.

## CHG-132 — isolated-mode sibling import in scheduled Plane backup runner

`CHG-132` updates `tools/operations/plane_backup_schedule.py` to load its sibling `plane_backup.py` via `importlib.util.spec_from_file_location` when executed under `python3 -I` (systemd `cap-plane-backup.service`) without relying on `PYTHONPATH` or mutating `sys.path`.

## CHG-134 — separate calibration and validation partitions in predictive ML v2

`CHG-134` records the project-lead-authorized partition reconciliation for
WP-ML-006. The canonical research specification rejects “Calibration =
Validation”; new M1/M2/M3 SplitManifest v2 contracts therefore keep VALIDATION
for model selection/tuning and CAL for fitting calibration artifacts. TEST is
used for independent discrimination and calibration-quality evaluation, and
FINAL remains sealed until protocol freeze. Group identities must remain
disjoint across these roles.

The approved CHG-090 M1 v1 recipe remains unchanged: it fits calibration on its
VALIDATION partition and evaluates on TEST. That behavior is legacy and does not
provide independent validation evidence. Existing v1 manifests, packages and
evidence remain byte-for-byte unchanged; there is no implicit CAL-to-VALIDATION
alias and no retroactive relabeling. New v2 ModelPackages bind the partition
schema version, split digest, CAL assignment digest/count, calibration version
and TEST evaluation provenance. Missing CAL assignments fail closed. This
change defines partition semantics only; it does not create eligible M2/M3 data,
claim performance, satisfy DEP-074/075, promote models, or mark a WP DONE.

## CHG-135 — approved versioned documentary EvidenceRefs in RCA output

`CHG-135` was approved by the authorized project owner on 2026-12-23 after
WP-TEST-002 added bounded compatibility-gate support for conditional `allOf`
and the existing `date-time`/`uuid` formats. Contract CI then classified adding
properties to the strict `ai.root-cause-assessment.v1` schema as
`BREAKING_CHANGE_REQUIRES_MAJOR`. The owner amended CHG-135 on 2026-12-23 to
class C2 and authorized `ai.root-cause-assessment.v2`; v1 remains unchanged and
both majors remain explicitly supported.

WP-RAG-003 adds an optional `documentary_evidence` collection and its separate
digest only in v2. The operational evidence collection and its existing digest
semantics remain unchanged. Documentary values must first resolve against the
exact CorpusVersion, complete canonical DocumentVersion membership, chunk span,
content digest, and explicitly selected RetrievalProfile identities. They
remain distinct from operational observations, with `RELEVANCE_ONLY` scoring
and no manufacturing, quality-disposition, or execution authority. Persisted
AI/BFF reads validate both RCA versions and their world binding; the Command
Center may render documentary records separately from operational evidence.
Candidate source rights/relevance acceptance remains external; no pending
candidate is approved or ingested by this change.

## CHG-136 — run-level canonical binding status and synthetic history seed isolation

`CHG-136` updates `services/manufacturing-simulator/src/manufacturing_simulator/history_binding.py` so `canonical_binding_status` (and bundle `core_binding_status`) reports `BOUND` only when every lot-level event carries verified Core snapshot, family, lot, route, operation, and resource bindings AND every `PROCESS_COMPLETED` event is `BOUND` with its serialized component. It also adds explicit `exclude_lot_ids` filtering in `capture_core_facility_bindings_v1` and `publish_physical_state_v1` so `seed.py` and `demo_lab.py` exclude `HISTORY_LOT_ID` consistently without weakening `CORE_BINDING_IDENTITIES_MISMATCH`.

## CHG-137 — WP-RES-001 experiment runner and RunManifest binding

`CHG-137` adds `tools/research_governance/experiment_runner.py` and versioned JSON schemas (`cap.experiment-definition/v1`, `cap.hardware-profile/v1`, `cap.run-manifest/v1`) binding `WP-RES-002` protocol-freeze/split/seed governance to `ReleaseManifest`, `EnvironmentManifest`, `HardwareProfile`, and immutable `RunManifest` emission with non-owner CLI invocation and `FINAL_TEST` isolation.
## CHG-138 — isolated Core, Twin, Vision, and schedule-activation read identities (WP-SEC-002)

`CHG-138` recovers the verified `WP-SEC-002` identity declarations (`cap-ai-core-reader`, `cap-simulator-history-vision-reader`, `cap-core-schedule-activation-facts-reader`, and `cap-ai-intelligence` `twin:scheduling-snapshot:read`) with ordered scope-removal barrier cleanly under canonical `CHG-138`.
## CHG-139 — authenticated Vision InspectionObservation read boundary (WP-VIS-001)

`CHG-139` deploys `services/vision-service/src/vision_service/observation_query.py`, contract `vision.inspection-observation-query.v1` with schema fixtures, `/healthz` readiness endpoint, and unit tests while preserving non-mutation read-only guarantees and oracle exclusion.

## CHG-140 — Simulator world snapshot/fork isolation and Scheduler counterfactual evaluation

`CHG-140` implements `WP-SIM-004` (`services/manufacturing-simulator/src/manufacturing_simulator/snapshot_fork.py`) providing digest-verified `WorldSnapshotV1`, bit-identical `restore_world_snapshot`, `fork_isolated_world` with Common Random Numbers (`common_random_numbers=True`) or `seed_override`, strict `WorldScopeMismatchError` guards, and Oracle-field rejection; and `WP-SCH-006` (`services/scheduler-service/src/manufacturing_scheduler/counterfactual.py`) evaluating candidate `RecoveryPlan` schedules in isolated forked worlds and binding `CounterfactualStatus.AVAILABLE` metrics onto `Candidate.counterfactual`.
## CHG-142 — Keycloak scope-removal prerequisite capability read-back

`CHG-142` updates `infra/compose/keycloak_service_clients.py` so the `remove_optional_scopes_after_verified` prerequisite read-back verifies `expected_scopes <= assigned_optional` and `(assigned_optional & capability) == expected_scopes`, preventing real Keycloak built-in OIDC optional scopes (`address`, `offline_access`, `phone`, `organization`, `microprofile-jwt`) from failing `t1-integration`.

## CHG-141 — Automation workflow history and audit surface

`CHG-141` implements `WP-AUTO-006` (`services/automation/src/automation/workflow_history.py`, contract `automation.workflow-history.v1`) projecting protected-action workflow state alongside verified `ActionBinding`, `ApprovalAuditLink`, and `CommandOutcome` records with content-digest integrity and authenticated FastAPI read endpoints (`/internal/v1/workflows/history`, `/internal/v1/workflows/{workflow_id}/runs/{run_id}/history`, `/healthz`).

## CHG-143 — quote ACTIVE status literal in excluded-lot binding query

`CHG-143` fixes a PostgreSQL SQL literal quoting bug (`h.status='ACTIVE'`) in `capture_core_facility_bindings_v1` in `services/manufacturing-simulator/src/manufacturing_simulator/operations/physical_state_store.py` so `demo-simulator-producer` startup succeeds against live PostgreSQL.

## CHG-144 — WP-RES-001 DEV/CAL BaselineRun evidence and DEP-124 readiness

`CHG-144` adds `tools/research_governance/schemas/baseline-run.v1.schema.json` (`cap.baseline-run/v1`), `tools/research_governance/baseline_runner.py`, process resource accounting in `experiment_runner.py`, executes six non-FINAL DEV/CAL `BaselineRun` runs under `evidence/WP-RES-001/dev-cal-baselines-2026-12-22/`, and binds `DEP-124` `READY` (`evidence/WP-RES-001/DEP-124-EVALUATION-READY-2026-12-22.md`) unblocking `WP-RES-006` START.

## CHG-145 — durable workflow history persistence, Temporal producer, and v2 branch isolation

`CHG-145` completes the producer-side `WP-AUTO-006` persistence and runtime integration for `services/automation` while preserving Batuhan Kaya as canonical WP owner and keeping `automation.workflow-history.v1` intact for existing Operations BFF (`WP-UI-010`) consumers. It adds the `automation.workflow_history_projection` PostgreSQL migration (`automation.migrate`), `PostgresWorkflowHistoryStore` (`cap_automation_runtime` writer / `cap_automation_history_reader` SELECT-only reader), `TemporalWorkflowHistoryProducer` with deterministic `workflow.now()` transitions and `cap_approval_audit` linkage, runtime entrypoints (`automation.history_api`, `automation.history_worker`), and versioned `automation.branch-workflow-history.v1` fail-closed branch-isolated query endpoints.

## CHG-146 — actor-bound read-only lookup for persisted AI AgentRuns

`CHG-146` adds a separate exact `ai:agent-run:read` service capability for
Operations BFF → AI Intelligence and a read-only lookup by AgentRunID. The
browser-facing BFF route is `GET /v1/ai/agent-runs/{agent_run_id}` with exact
`run_id` and `branch_id` query bindings; the internal AI route is
`GET /v1/agent-runs/{agent_run_id}`. World is taken from BFF configuration.
The BFF derives subject and roles only from the verified session and signs a
short-lived assertion for the exact world/run/branch and current read
correlation. AI compares asserted subject, world, run and branch against the
durable AgentRun row before returning it; a missing or mismatched row is
reported generically without revealing foreign-run existence.

The route reuses the existing `ai.application-run.v1` response and preserves
generic persisted output. If a stored output identifies itself as
`ai.root-cause-assessment.v1`, the read path validates that contract and requires
its world to match the authenticated query binding before returning it. This route
does not produce RCA assessments. Structured `INSUFFICIENT_EVIDENCE`, gaps and
conflicts remain output, never negative evidence. This capability does not create
runs or permit Core mutation, approval, dispatch or protected execution.
The BFF service-client catalog reconciles the exact existing CHG-107 AI-create
and HITL read/decide grants and the existing CHG-114 Core order-query grant,
plus this new AI read grant. Separately, the catalog assigns the CHG-118 Core
order-query grant only to `cap-ai-core-reader` and removes it from
`cap-ai-intelligence`; the canonical `cap-twin` CHG-100 grants remain intact.
The dedicated reader secret is plumbed through stack secret generation and the
identity inventory and is not exposed to the browser or BFF. No wildcard or
protected-execution scope is added. Exact live Keycloak readback remains
required before runtime integration acceptance.

## CHG-150 — offline synthetic M3 defect taxonomy and traceable labeling pipeline

`CHG-150` adds `ai_intelligence.predictive.m3_synthetic_labels` implementing Project Lead Decision D: a frozen SHA-256-verified defect taxonomy (`FROZEN_M3_DEFECT_TAXONOMY_V1`) and offline synthetic `M3Dataset` builder (`build_synthetic_m3_dataset`) that preserves exact component, route visit, operation, revision, world, run, and branch provenance, rejects Oracle/prediction/Vision-conflated leaks and `FINAL` partition access, and marks every bundle explicitly as synthetic without authorization for `FINAL` evaluation, model promotion, or real-world accuracy claims.

## CHG-149 — dedicated cap-ai-vision-reader service identity and Vision observation allowlist

`CHG-149` adds the dedicated `cap-ai-vision-reader` Keycloak confidential client (`CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET`) with only the optional `vision:inspection-observation:read` scope at audience `vision-service`, separates it cleanly from `cap-simulator-history-vision-reader`, `cap-ai-core-reader`, and `cap-ai-intelligence`, and updates `vision_service.observation_query` to verify an explicit bounded allowlist via `CAP_VISION_READ_ALLOWED_CLIENTS` while failing closed on any unauthorized client, audience, or scope.

## CHG-151 — independent canonical Core cohort seed and disjoint M2 history exporter

`CHG-151` extends `cap_demo_runtime.history_seed` with an explicit opt-in 10-cohort independent Core entity seed (`CAP_ENABLE_INDEPENDENT_HISTORY_COHORT_SEED=1`) and adds `cap_demo_runtime.m2_cohort_export` to generate immutable Core-bound `simulator.operational-history-export.v3` bundles across 10 disjoint `(product_family, equipment, route, order, lot, serialized_component)` lineages with fail-closed cross-export overlap verification and no-overwrite protection.

## CHG-152 — Scheduler candidate-generation HTTP runtime service and dispatch-facts producer

`CHG-152` adds `manufacturing_scheduler.migrate`, `manufacturing_scheduler.store`, `manufacturing_scheduler.api`, and `manufacturing_scheduler.__main__` (`serve` / `migrate`), persisting immutable `CANDIDATE_ONLY` `RecoveryPlan` proposals (`ValidationStatus.NOT_RUN`) and bound `DispatchFactRecord` rows in a least-privilege PostgreSQL 18 `scheduler` schema while serving authenticated `GET /internal/v1/dispatch-facts` (`scheduler.dispatch-facts-query.v1`) and `POST /internal/v1/recovery-plans`.

## CHG-153 — Core InspectionRequested outbox producer and Vision relay routing

`CHG-153` adds `manufacturing_core.events_inspection_v1` and `manufacturing_core.inspection_request.CoreInspectionRequestProducer` to emit idempotent `InspectionRequested` events into `core.outbox` after verifying canonical `Lot`, `SerializedComponent`, `RouteVisit`, active holds, and non-Oracle `cap.artifact-ref/v1` bindings, along with opt-in `CAP_ENABLE_INSPECTION_RELAY=1` subject routing to `inspection.requested.v1` in `cap_demo_runtime.relay` and the `cap_demo_runtime.vision_inspection_producer` CLI.

## CHG-154 — approval-audit read-only grant helper and DEV/CAL RCA-B1 / VIS-F2 scoring interfaces

`CHG-154` adds `cap_approval_audit.postgres.grant_approval_audit_reader` (`SELECT`-only on `audit.approval_records`, `audit.approval_consumptions`, `audit.approval_requests` for restricted roles) and adds frozen `DEVELOPMENT`/`CALIBRATION` baseline scoring contracts (`cap.rca-case-set/v1`, `cap.rca-baseline-score/v1`, `cap.vision-baseline-eval/v1`) and deterministic `RCA-B1` / `VIS-F2` evaluators in `research_governance.rca_vision_baselines`.

## CHG-155 — authenticated protected-action initiation producer handoffs

`CHG-155` records the approved design for authenticated BFF-to-Automation admission of the existing approval-gated workflow. Yavuz owns the BFF producer contract, least-privilege Keycloak capability mapping, and signed session-derived ActorContext. Batu owns the Automation receiver contract, exact proposal/world/revision/context validation, and existing Temporal workflow admission. Asrın's WP-EVT-002 consumer adapter is sequenced after both owner-published contracts. `202` means admission only; approval, execution authorization, canonical effect, and effect verification remain separate. The exact producer handoff requirements are in `09_change/CHG-155.yaml` and `09_change/CHG-155_Handoff.md`.

## CHG-156 — versioned authenticated RCA application invocation

`CHG-156` adds strict `ai.rca-invocation.v2` request and registry contracts for authenticated `ROOT_CAUSE_ASSESSMENT`, bound to the durable run, world, run/branch, correlation, incident and base revision. V2 carries retrieval intent only; operational evidence and documentary citations remain server-resolved through trusted adapters and current rights-bound retrieval. Existing `ai.application-invocation.v1` remains byte-for-byte unchanged and continues to mean deterministic `SIGNAL_TRIAGE`. The application-run response envelope remains on its existing generic v1 schema, while RCA result records use `ai.root-cause-assessment.v2`. The AI application now has a `/v2/agent-runs` application binding component for strict schema validation, signed actor/service authentication, durable idempotency, and incident/revision/world-bound v2 output. The route is registered only when a trusted server-side handler is supplied; the current environment factory does not supply one. Focused application tests and the rights-filtered caller component are recorded separately. Production provider/task-policy/run-grant composition, live Qdrant retrieval, BFF v2 consumer integration, and integrated RAG acceptance remain pending; this does not establish full WP-AI-003 or WP-RAG-004 acceptance.

The Operations BFF v2 consumer handoff, including exact route, client scope, signed actor and trace bindings, request fields, idempotency behavior, and pending integration checks, is recorded in `docs/09_Change_Control_Process_CHG-156_BFF_Handoff.md`. It preserves Yavuz's ownership of the BFF consumer and identity grant.

`CHG-157` is approved with conditions as a C3 change. WP-CORE-001 owns an append-only canonical `QualityExcursion` record and its authenticated idempotent producer write boundary; Core persists confirmed quality decisions and does not detect excursions. WP-CORE-004 owns the additive `core.rca-operational-context.v1` query bound to incident, world, run, branch and exact Core base revision. Batuhan confirmed Simulator ownership of immutable world identity/classification at world creation and the `simulator.world-context.v1` producer direction (`PRIMARY`, `WHAT_IF`, `REPLAY`, `EVALUATION`; exact world/run/branch binding and optional parent). The project lead accepted that direction in principle. Reconciliation of contradictory legacy world-kind language and AI policy enums remains a governance condition; consumer values fail closed, and REPLAY never inherits PRIMARY execution authority. The Core scope is traced under the existing FR-CORE-001, FR-CORE-004, FR-CORE-005, FR-CORE-013 and FR-CORE-016 requirements; no extra requirement IDs are introduced. The RCA production route, BFF enablement and integrated acceptance remain gated on the published Simulator contract, an accountable rights decision and eligible active CorpusVersion/RetrievalProfile, an approved and evaluated provider/AIBehaviorBundle, and Yavuz-owned deployment and least-privilege identities. No caller-supplied targets, quality detection by Core, event-history scan, manufacturing mutation, protected-action authority or inference from incident text is introduced. CHG-157 also approves Kernel-boundary precision for DEP-044 and DEP-046 (HARD + START, COMPONENT_READY): DEP-044 requires only the current deterministic Kernel world-state, queue/clock, named RNG and execution export/restore primitives, with exact-source producer-boundary tests and the existing event-order, simulated-time and named-stream tests as evidence; DEP-046 requires only Kernel event execution and ExecutionContext access to simulation state and named simulation RNG streams, where the absence of an Oracle-specific Kernel port or stream is an interface fact, not Oracle isolation. Based on the exact-candidate evidence in `evidence/CHG-157/DEP-044-046-kernel-boundary.json` (candidate `8b579d7f396c2070e313f423669d866f0415f78b`: CI run 52944003737 `ci-scope`, `t1-static`, `t1-contract`, `t1-unit` and `ci-gate` succeeded, `t1-integration` skipped by path selection, projectctl run 52944003739 succeeded), both edges are READY at their COMPONENT_READY boundary only; this is not integration evidence. Snapshot persistence, full restore, fork and isolation acceptance remain outstanding in WP-SIM-004, and Oracle subjects/schema, credentials, runtime denial, security and integration acceptance (AV-SCEN-11) remain outstanding in WP-SIM-005 and DEP-047; neither WP nor CHG-157 is DONE, and no Core revision authority, protected-action permission or Oracle security posture changes. See `09_change/CHG-157.yaml` and `09_change/CHG-157_Handoff.md` for the exact scope and evidence boundary.
