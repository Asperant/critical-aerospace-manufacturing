# WP-EVT-001 selected DoD assessment — current main aa9d138 — 2026-12-08

Exact current main: aa9d138bd633513f78edf52383814e0136603ef3. Registry implementation PR #73 and baseline-fallback PR #232 remain the technical closure.

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | Registry, producer-authority, boundary, compatibility/versioning and pure publisher-permission primitives exist. Production subjects, runtime identity bindings and broker ACL installation are not specified or established. |
| DOD-WP-02 | PASS | Exact-main trace validation passed 12 checks with zero findings; strict drift passed. FR-EVT-001/006/008 and NFR-DATA-005 remain EVIDENCE_PENDING. |
| DOD-WP-03 | PENDING | Focused contract tests passed 286 tests. Exact-main ci and release passed, but projectctl-full-regression run 47992208214 failed because test_dependency_baseline_and_findings expected 162 PRECISION_MISSING diagnostics and observed 161. |
| DOD-WP-05 | PENDING | No real broker-enforced integrated producer/consumer scenario was executed. External Core outbox, NATS/JetStream and consumer adoption remain at their canonical owners and dependency gates. |
| DOD-WP-06 | N/A | This is a contracts/policy library with no runtime service or health endpoint; the existing CLOSEOUT and package README support this disposition. |
| DOD-WP-12 | PASS | Async subjects are synthetic unit fixtures. No production subject, live broker acceptance, factory data or final research result is claimed. |

The owner-executable registry and policy implementation is assessed complete. The exact remaining acceptance is production contract/subject/identity binding and broker-enforced integrated downstream validation. No DONE transition is claimed.
