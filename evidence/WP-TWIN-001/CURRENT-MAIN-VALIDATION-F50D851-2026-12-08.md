# WP-TWIN-001 exact-main validation — F50D851

Exact current source main: `f50d8516bc97567ca8828addce11543f73b3a4f4`. Technical closure remains PR #333 / `6925609448e5e153d65115a1dd3d1eab448f6348`. This evidence-only refresh updates the run, bundle and WP-owned trace references; product behavior and requirement evidence states are unchanged.

## Current-main CI

| Workflow | Run | Result |
|---|---:|---|
| ci | 48024181677 | success; `ci-gate` passed |
| projectctl-full-regression | 48024181834 | success |
| release | 48024181790 | success |

At exact main `f50d851`, T1 unit passed the shared Twin projection suite (27 passed, 9 deselected); Pyright reported zero findings. The exact-main `t1-integration` job was skipped by its changed-scope gate because the f50d851 main change contained evidence, RTM and trace artifacts only. REAL PostgreSQL 18/NATS integration last ran at `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`: 5 integration smoke tests (including broker recovery), 2 Core outbox-to-Twin tests and 8 Twin PostgreSQL projection tests passed. Direct Git comparison confirms scoped Twin implementation and integration test paths are byte-identical from `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a` through `f50d8516bc97567ca8828addce11543f73b3a4f4`. No integration execution at `f50d8516bc97567ca8828addce11543f73b3a4f4` is claimed.

Trace registry validation and strict drift passed after updating only WP-owned evidence bindings; requirement evidence states remain unchanged. The EvidenceBundle hashes WP-local evidence/source artifacts; trace/RTM consistency is validated separately so another WP's registry updates do not rewrite this bundle.

## Acceptance boundary

EV-L5, formal AV-SCEN-01/E2E-01, deployed service identity acceptance and broader integration readiness remain pending at their existing gates. Generated test payloads are not factory observations. No Plane lifecycle or final project readiness claim is made.
