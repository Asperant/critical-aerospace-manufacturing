# WP-CORE-004 current-main owner-scope verification — 2026-12-08

Owner: Asrın Dündar. Exact canonical main: aa9d138bd633513f78edf52383814e0136603ef3.
Implementation PR #178 merged at d2753de2d6f142fca822c055a6ff6d3a809a40bf.

## Canonical scope and startability

The current canonical context selects FR-CORE-009/010/011/012 and DOD-WP-01/02/03/04/06/07/12. Product startability is STARTABLE. DEP-029 remains HARD at INTEGRATION@COMPONENT_READY and NOT_READY, a later-stage gate.

## Focused REAL PostgreSQL acceptance

At exact source main aa9d138, the focused disposable PostgreSQL 18.6 suite passed 138 tests in 20.58 seconds. It covers rework history, split/merge lineage, persistence, replay/history and genealogy queries. The disposable container was loopback-only, had no persistent volume and was removed after execution. The protected ExecuteApprovedReworkDirective command is not exercised because its canonical approval and command binding do not exist.

A separate earlier WP-NORMAL scale-sanity run and its synthetic measurements remain recorded in the prior run package. They are not presented as measurements from this run or as production performance claims.

## Exact-main CI and trace

At aa9d138, ci run 47992208140 and release run 47992208203 succeeded. projectctl-full-regression run 47992208214 failed at test_dependency_baseline_and_findings: the assertion expected 162 PRECISION_MISSING diagnostics but the current dependency graph produced 161. This failure is outside WP-CORE-004. It remains an actual failed repository check; no green full-regression claim is made.

Trace validation passed all 12 checks with zero findings, and strict drift passed. FR-CORE-009/010/011/012 remain EVIDENCE_PENDING; no trace coverage state was promoted.

## Remaining WP-owned gap

DOD-WP-01 and DOD-WP-04 remain PENDING. Canonical records identify missing semantics for ExecuteApprovedReworkDirective: an authoritative approved-directive lookup, a lifecycle transition producer interface and a frozen protected-command binding for target, actor, WorldID, proposal/version, state revision, expiry, policy and idempotency. Implementing this command without those bindings would invent protected-action semantics.

The 138 focused tests do not replace those missing negative authorization cases. No DONE transition is claimed. DEP-029, AV-SCEN-01, BENCH-E2E-001 and BENCH-RQ1-001 remain at their owned later-stage scopes. No factory, production or certification claim is made.
