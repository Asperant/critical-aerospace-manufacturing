# WP-EVT-001 current-main owner-scope verification — 2026-12-08

Owner: Asrın Dündar. Exact canonical main: aa9d138bd633513f78edf52383814e0136603ef3. Registry implementation PR #73 merged at d8388a7e6c7f5c93ffc3c4343bbe6246a5d0269f; baseline-fallback PR #232 merged at 86eab529ca86166b0bdde3b619d2a5f2d3817cc0.

## Canonical scope and startability

Current context selects FR-EVT-001/006/008 and NFR-DATA-005, with DOD-WP-01/02/03/05/06/12. Startability is STARTABLE. DEP-021 is HARD/START@CONTRACT_READY and READY for the explicitly bounded core.order-query.v1 slice.

The existing package provides the Git-backed contract registry, schema and fixture validation, producer authority registry, boundary validation, compatibility/version checks, CI gate, explicit subject-binding catalog model and pure publisher-permission projection. CHG-074 establishes a bounded current-main Core event-contract predicate at CONTRACT_READY; it does not establish global DN-EVT-CONTRACTS, broker delivery, ACL installation or downstream integration.

## Focused contract tests

At exact source main aa9d138, seven focused contract test modules passed 286 tests in 3.37 seconds. The tests cover registry declarations, schema references, compatibility/versioning, producer/consumer boundaries, stream-catalog validation and deterministic publisher-permission policy. Async subject examples are synthetic fixtures. No NATS/JetStream broker or live consumer was used.

## Exact-main CI and trace

At aa9d138, ci run 47992208140 and release run 47992208203 succeeded. projectctl-full-regression run 47992208214 failed at test_dependency_baseline_and_findings: expected 162 PRECISION_MISSING diagnostics, observed 161. This repository failure is outside WP-EVT-001 and remains an actual failed check; no green full-regression claim is made.

Trace validation passed 12 checks with zero findings, and strict drift passed. FR-EVT-001/006/008 and NFR-DATA-005 remain EVIDENCE_PENDING; no coverage state was promoted.

## Remaining acceptance and binding boundary

DOD-WP-01 remains PENDING. The current package README explicitly states that no production stream/subject bindings are introduced because the real Core exemplar is a synchronous query. It also states that the pure publisher-permission projection is not a NATS identity/account configuration or live ACL installation. The canonical production subject namespace and service-identity-to-broker binding are not specified. Inventing either would change contract semantics and authority.

DOD-WP-05 remains PENDING. The F0 integrated acceptance path with actual broker enforcement and producer/consumer adoption has not been executed. Core outbox, NATS runtime and consumer integrations remain at their owning WP/dependency boundaries. DOD-WP-06 is N/A because this library is not a runtime service or health endpoint.

No new contract name, production subject, broker ACL, runtime identity, service boundary or cross-owner implementation was added. Owner-executable registry/policy work is assessed complete; external integration acceptance and canonical binding details remain open. No DONE transition is claimed.
