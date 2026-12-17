# WP-AI-003 contract slice verification

**Source revision:** `6cb1b4fc09428c7049d8160e7277f597de14388c`

**Base:** `origin/main` at `4996ebde096f6c5ff841a15d7ab93e1ccabd56db`
**Requirements:** `FR-AI-005`, `FR-AI-006`, `FR-AI-007`, `FR-AI-008`
**Toolchain:** locked CI environment, CPython 3.11.16

## Implemented and checked

- Added the versioned `ai.root-cause-assessment.v1` artifact contract and producer authority binding.
- Added validated `InspectionObservation.v1` intake that preserves Vision observation identity and run provenance. `NOT_EVALUATED` is recorded as a gap; it is not treated as no defect or as a quality disposition.
- Added assessment validation for evidence references, supporting/counter evidence separation, conflicts, missing/tool-failed sources, and `INSUFFICIENT_EVIDENCE` abstention.
- Added the suite to CI and regenerated the trace views. FR-AI-005…008 remain `VERIFY_PLANNED` with evidence `NOT_YET_EXECUTED`.

## Verification results

Command:

```text
uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests ci/tests/test_contract_registry.py ci/tests/test_contract_schema_references.py ci/tests/test_vision_inspection_observation_contract.py -q
```

Result: **346 passed**. One Qdrant local-mode payload-index warning was emitted by the existing RAG access suite.

Also passed:

- Ruff check and format check for the changed Python files.
- Pyright for `root_cause_assessment.py`: 0 errors, 0 warnings, 0 informations.
- Contract schema validation: 45 schemas and 12 tracked instances.
- Test strategy validation: 256 test files, 107 suites, 0 violations.
- `cap_trace validate` and `cap_trace drift --strict`.
- `projectctl validate` and `projectctl startability WP-AI-003` (`STARTABLE`).
- `git diff --check`.

## Limits

The Vision payload used in mapper tests is the repository’s synthetic contract fixture. This slice does not establish NATS delivery, real Vision-to-RCA runtime consumption, DEP-068 integration readiness, RAG/genealogy integration, AV-SCEN-03, BENCH-RQ1-001, or model performance. No model-performance or production-data claim is made.
