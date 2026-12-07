# WP-VIS-009 — Oracle-taint guard for Vision inputs: evidence

Owner: Selman Özdemir · supporting reviewer: Batu (advisory, CHG-018) · F1 · M3/S5–S6 ·
readiness node DN-VIS-SERVING · requirement FR-VIS-013 ("Formal Vision inference SHALL
NOT obtain hidden evaluator/Oracle labels as runtime inputs").

Architecture: ARCH-VIS-INFER, ARCH-WORLD-EVALZONE; 02 §"Oracle / Evaluator Architecture"
taint rule, DATA-INV-19 (Oracle lineage cannot be lost), DATA-INV-20 (Oracle-derived
features are never an operational model input).

Verification families: TEST-VIS-ORACLE-NEG (this WP, CI + INTEGRATION); AV-SCEN-11
(Yavuz, scenario) and BENCH-VIS-001 (evaluation lane) are later-stage and not claimed.

## Deliverables (04 card)

| Deliverable | Where | State |
|---|---|---|
| input allowlist enforcement | `services/vision-service/src/vision_service/taint.py`, applied in `request.parse_request` and before every byte read in `pipeline.inspect` | done for the Vision request and artifact boundary |
| taint rejection tests | `tests/test_oracle_taint.py` (TEST-VIS-009-001, unit), `tests/test_oracle_taint_integration.py` (TEST-VIS-009-002, REAL SeaweedFS) | written; unit run locally, integration runs in CI only |

## Allowed input (the allowlist)

Vision inference consumes exactly:

1. the request fields `inspection_request_id`, `inspection_run_id`, `world_id`, `subject`
   (five opaque identities) and `artifact`. Any other field is rejected
   (unchanged from WP-VIS-001).
2. an artifact admitted by `taint.check_input_artifact`:
   - `classification` ∈ {`PUBLIC_INTERNAL`, `INTERNAL`, `SENSITIVE`}.
     `RESTRICTED_ORACLE` and any level added later are rejected until this allowlist
     is changed on purpose.
   - `artifact_type` = `inspection_image`.
   - `provenance.source_artifacts` is empty. A reference names its upstream
     artifacts without versions, so Vision cannot check their classification.
     A derived image is therefore refused, not trusted.
   - every `provenance.source_refs` kind is `inspection_request`. Evaluator
     lineage (`evaluation_run:…`) and any kind not on the list is refused.
3. pixels only. The PNG decoder reads IHDR/IDAT and ignores every other chunk.
   JPEG decoding keeps only the RGB array. Text chunks, comments and EXIF never
   reach preprocessing or inference.

The artifact check runs twice: on the reference the requester supplies, and on the
store's own view (`ArtifactStore.current`) right before the bytes are read. When the
store is bound to the artifact registry, a request cannot launder an Oracle artifact
by relabelling its copy of the reference. Taint rejection raises `OracleTaintError`, a
`RequestError` subclass. The worker NAKs it and publishes nothing, the same
fail-closed path as every malformed request. Rejection messages name fields and
policy only, never values.

Observability: the worker logs each taint rejection as a structured WARNING
(`rejection=ORACLE_TAINT`, `event_id`, `correlation_id`, field-only `reason`) and
counts it in `VisionWorker.metrics()["oracle_taint_rejected"]`, separately from the
generic consumer `failed` count (`tests/test_worker.py`).

## Verification (2026-12-07, branch `wp/WP-VIS-009-oracle-taint-guard` on main `77e7e6e`)

Toolchain: `uv run --project ci --locked`, Python 3.11, `PYTHONPATH=ci:ci/scripts`, as in CI.

| Check | Result |
|---|---|
| vision-service non-integration tests (CI step "Vision inspection pipeline tests and typing") | 94 passed, 3 deselected |
| of which `test_oracle_taint.py` (TEST-VIS-009-001) | 20 passed |
| mutation check: guard disabled (`read_input` → plain read, `check_input_artifact` → no-op) | 12 of the taint/request tests fail, so they detect the guard's absence |
| `tools/demo-runtime/tests` (Demo Lab uses `parse_request` and `inspect`) | 5 passed |
| ruff, ruff format, pyright strict (vision-service) | clean |
| static ratchet, architecture boundary rules, test strategy (206 files / 67 suites), trace validate + drift | PASS |
| `test_oracle_taint_integration.py` (TEST-VIS-009-002, REAL SeaweedFS) | not run locally: this account has no Docker access. Without infra it fails (never skips). |

### REAL SeaweedFS integration (CI)

The step "Vision Oracle-taint negative tests over REAL SeaweedFS (WP-VIS-009)" was
skipped on PR #293 (PR runs never select `t1-integration`) and on main `c7a8f65`
(run 47792289520): ci-scope reported `integration= false`, because its path list did not
include the guard. #298 adds `vision_service/taint.py` and the integration test to that
list.

| Run | Commit | Result |
|---|---|---|
| ci `push` run 47793070454, job `t1-integration` 146540062860 | `61d2078` = main `c7a8f65` + the #298 scope fix (Vision code identical to main) | step success: `test_oracle_taint_integration.py` 3 passed (oracle-classification, evaluator-lineage, relabelled Oracle image refused before the real read). WP-VIS-001 REAL SeaweedFS pipeline and WP-EVT-003 steps also passed. |

The main run at the #298 merge SHA is the post-merge confirmation.

Negative paths covered: Oracle classification; derived artifact; five evaluator or
unknown lineage kinds; relabelled reference whose store view is Oracle, evaluator-lineage
or derived (rejected with zero reads); PNG tEXt/zTXt and JPEG comment/EXIF labels
(`oracle_label`, `ground_truth`, `defect_present`, `scenario_id`) leave the perception
output byte-identical; the observation carries no classification, provenance or lineage
string; no rejection message echoes a value.

## What this evidence does not claim

- **The production reader is not yet bound to the artifact registry.**
  `worker.artifact_store_from_env()` builds `ArtifactStore` without a registry, so
  `current()` returns the requester's reference. In production today the
  classification check therefore trusts the producer-supplied
  `cap.artifact-ref/v1` claim (storage and checksum are still verified). The
  relabelling defence is proven with a registry view (unit: in-memory; integration:
  REAL SeaweedFS plus an in-test registry view). Binding the worker to the
  WP-OBJ-001 registry needs a registry DSN and runtime role in the Vision
  deployment. That is a runtime binding (DEP-058, DN-RT-OBJ, Yavuz) and is not
  done here.
- Oracle isolation at the identity and network layer (no Oracle credentials for
  vision-service, INT-INV-14) is platform/security scope and is validated by
  AV-SCEN-11. It is not claimed here.
- Model-package and training-lineage taint (DATA-INV-20 for models) belongs to
  ModelPackage governance (WP-VDATA-004).
- FR-VIS-013 is **not** verified. Its acceptance is CI + INTEGRATION + EVALUATION
  at EV-L5. This WP supplies the CI evidence and the INTEGRATION evidence above
  (REAL SeaweedFS, run 47793070454). EVALUATION (BENCH-VIS-001) is later work.
