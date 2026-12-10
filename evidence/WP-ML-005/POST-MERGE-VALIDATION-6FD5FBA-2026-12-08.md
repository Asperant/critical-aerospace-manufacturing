# WP-ML-005 post-merge validation — 2026-12-08

**Work package:** WP-ML-005 — Common prediction contract and publication  
**Merged PR:** [#374](https://github.com/Asperant/critical-aerospace-manufacturing/pull/374)  
**Merge commit:** `474f5a5a155810359734892158faa44c21617cec`  
**Validated current main:** `6fd5fba3980de856eeadb8fedadc8d248f1661c8`  
**Focused local verification tree:** `f3a3e506f01303443875fb7c233c2eaa7404ea0d` (same ML-005 source as current main)

## Post-merge checks

| Check | Result |
|---|---|
| Current-main `ci` run `48126417214` | SUCCESS on exact `6fd5fba3980de856eeadb8fedadc8d248f1661c8` |
| Current-main `projectctl-full-regression` run `48126416739` | SUCCESS on exact main |
| Current-main `release` run `48126416726` | SUCCESS on exact main |
| Focused Prediction contract and registry tests | PASS, 113 tests |
| Contract registry validation | PASS, 35 schemas / 12 instances |
| Test strategy | PASS, 225 test files / 83 suites / 0 violations |
| Static ratchet and architecture boundaries | PASS |
| Ruff and Pyright for publisher and contract tests | PASS; Pyright 0 errors |
| Trace strict drift and validation against current main | PASS, 306 requirements / 3,225 edges |

The focused run covered the common versioned prediction contract, model/package
identity and applicable input revision, malformed and abstention/uncertainty
negative cases, event envelope and world/target revision binding, and the
JetStream adapter's stable message-ID mapping. The canonical event name is
`PredictionGenerated` throughout the schema, publisher and tests; the roadmap
projection is corrected in this follow-up to match.

## Acceptance boundary

The M1/M2/M3 examples remain synthetic contract fixtures. No live NATS publish,
running model-serving worker, real M1/M2/M3 inference, MLflow ModelPackage lookup,
downstream consumer, or model behavior/evaluation run was performed. This record
does not claim model accuracy, factory performance, or DEP-074/DEP-075 acceptance.
`FR-ML-004` and `FR-ML-005` trace evidence remains `NOT_YET_EXECUTED` in the
canonical registry; no EvidenceID was invented. Full WP acceptance/DONE is not
claimed.
