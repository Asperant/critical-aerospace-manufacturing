# DEP-065 readiness: DN-VIS-OBSCON → DN-AI-RCA

Predicate (05, unchanged): CONTRACT / HARD / START at CONTRACT_READY. Unblock evidence:
"contract merged + contract tests green + example fixture published (stable fixtures)".
Precise requirement: "AI must not wait for final Vision accuracy". Producer owner:
Selman (WP-VIS-001); consumer owner: Asrın (WP-AI-003, WP-AI-006).
This change moves only the DEP-065 status from NOT_READY to READY. Kind, strength,
stage, readiness and predicate text are unchanged.

Bound to `origin/main` `fb0e94e6cf5434db232f61b457923f1a73f65d30`.

| Predicate element | Current-main fact |
|---|---|
| Contract merged | `vision.inspection-observation.v1` (EVENT payload), on main since `517203d` (WP-VIS-001, merged via PR #206). Registry `packages/contracts/registry/vision.inspection-observation.v1.json` (sha256 `2b36b038…`); schema `services/vision-service/contracts/v1/inspection-observation.v1.schema.json` (sha256 `e4a94e78…`). |
| Contract tests green | `ci/tests/test_vision_inspection_observation_contract.py`: 37 passed at `fb0e94e` (locked CI toolchain, 2026-12-11). Main CI at `fb0e94e` succeeded: ci 48686476422, projectctl-full-regression 48686476359, release 48686476602. The same tests run in every CI `ci/tests` step. |
| Stable example fixtures published | Registry-declared, schema-validated SYNTHETIC TEST fixtures in `services/vision-service/contracts/v1/`: `inspection-observation.defect-candidates.json` (`7c18a439…`), `inspection-observation.no-defect-candidates.json` (`3ef0ad0d…`), `inspection-observation.not-evaluated.json` (`9273b03d…`), `inspection-observation.degraded-input.json` (`fcfdbfc5…`). Fixed identifiers; a change requires a contract version change. |

Not claimed: Vision model accuracy, runtime binding of trained models, or real
observation integration. Those are later gates (for example DEP-068); per the
precise requirement, AI does not wait for them.

PR #180 (the original slice-1 branch) is superseded: its content reached main via
PR #206, and the branch now conflicts.
