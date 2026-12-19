# DEP-077 contract readiness evidence

Date: 2026-12-19  
Work package: WP-AI-003  
Readiness level: `CONTRACT_READY` only

## Canonical contract proof

- PR [#507](https://github.com/Asperant/critical-aerospace-manufacturing/pull/507) merged at `7069b4877dc6a7739a7b1739485f79a09158ccf1`.
- It registers `ai.recommendation.v1` / IC-AI-004, including the versioned Recommendation and nested ActionProposal schema, allowed action vocabulary, immutable proposal binding, and `PROPOSAL_ONLY` authority semantics.
- The canonical example is `services/ai-intelligence/contracts/v1/recommendation.hold-human-required.example.json`; its registry-pinned SHA-256 is `eae2f9415a1c32c2c61c45483f7b59be1d9bf7387112f65fbeacd1ec1b7799c1`.
- Current PR and push CI, contract, static, unit and projectctl checks passed before merge. The exact-main checks at the merge revision also passed: CI `50418599794`, projectctl full regression `50418600106`, release `50418599817`.

This satisfies DEP-077's stated contract predicate: merged contract, green contract tests, and published fixture. It does not establish live proposal generation, real Core/Twin reads, approval acceptance, protected-action execution, AV scenario acceptance, or WP-AI-003 DONE. Those remain separate integration/acceptance gates.
