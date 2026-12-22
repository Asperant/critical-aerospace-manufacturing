# DEP-124 Evaluation Readiness & DEV/CAL BaselineRun Evidence

Date: 2026-12-22
Work Package: `WP-RES-001` (`CHG-144`)
Satisfies Start Gate: `DEP-124` (`DN-RES-DATASCEN` -> `DN-RES-BASELINES`, `HARD / START @ EVALUATION_READY`) -> unblocks `WP-RES-006` START
Execution Owner: Antigravity (single execution owner coordinated with Codex Agent 3)

## Implemented Producer Functionality

- Schema: `tools/research_governance/schemas/baseline-run.v1.schema.json` (`cap.baseline-run/v1` matching `docs/01` §§226, 238 and `docs/02` §8680).
- Executable DEV/CAL Baseline Runners: `tools/research_governance/baseline_runner.py` wrapped into `tools/research_governance/experiment_runner.py` (`BUILTIN_EXECUTORS`), capturing real wall-clock, CPU user/system time, peak RSS bytes, SHA-256 `evidence_refs`, and immutable `run-manifest.json` + `baseline-run.json` + `baseline-metrics.json` while forbidding unprotected `FINAL_TEST` execution.

## Reproducible Non-FINAL DEV & CAL BaselineRun Results

Configs: `evidence/WP-RES-001/dev-cal-baselines-2026-12-22/config/`
Runs: `evidence/WP-RES-001/dev-cal-baselines-2026-12-22/runs/`

| BaselineRun ID | Partition | Definition | Status | RunManifest SHA-256 | BaselineRun SHA-256 | Measured Metrics |
|---|---|---|---|---|---|---|
| `bl-run-dep124-ai_triage-cal-001` | `CALIBRATION` | `AI-TRIAGE-B1` | `SUCCEEDED` | `08b07255f0f1...` | `a969a172294a...` | `{"abstain_rate": 0.25, "anomaly_recall": 1.0, "case_count": 4, "classification_accuracy": 1.0}` |
| `bl-run-dep124-ai_triage-dev-001` | `DEVELOPMENT` | `AI-TRIAGE-B1` | `SUCCEEDED` | `6e6d10ea4427...` | `8345bac2784c...` | `{"abstain_rate": 0.25, "anomaly_recall": 1.0, "case_count": 8, "classification_accuracy": 1.0}` |
| `bl-run-dep124-m1_history-cal-001` | `CALIBRATION` | `ML-M1-PRIOR-LOGISTIC-V1` | `SUCCEEDED` | `700b5313d350...` | `b0046392d9d0...` | `{"logistic_brier_h10": 0.032727, "logistic_ece_h10": 0.0, "prior_brier_h10": 0.0384, "sample_count": 50}` |
| `bl-run-dep124-m1_history-dev-001` | `DEVELOPMENT` | `ML-M1-PRIOR-LOGISTIC-V1` | `SUCCEEDED` | `35061e66e016...` | `14aa4bc9cda7...` | `{"logistic_brier_h10": 0.070744, "logistic_ece_h10": 0.050909, "prior_brier_h10": 0.0752, "sample_count": 100}` |
| `bl-run-dep124-scheduler-cal-001` | `CALIBRATION` | `SCH-B1..SCH-B5` | `SUCCEEDED` | `543b3add3394...` | `6fe87d602b7c...` | `{"edd_max_tardiness_ticks": 82, "fifo_mean_tardiness_ticks": 30.833333, "fifo_on_time_rate": 0.25, "policies_evaluated": 5, "spt_mean_flow_ticks": 59.583333}` |
| `bl-run-dep124-scheduler-dev-001` | `DEVELOPMENT` | `SCH-B1..SCH-B5` | `SUCCEEDED` | `789717cf0e63...` | `db5704a86ed7...` | `{"edd_max_tardiness_ticks": 58, "fifo_mean_tardiness_ticks": 21.875, "fifo_on_time_rate": 0.291667, "policies_evaluated": 5, "spt_mean_flow_ticks": 50.166667}` |

## Scope & Safety Boundaries

- Zero `FINAL_TEST` data accessed or executed.
- Zero Oracle data included (`oracle_data_included=false`, `final_partition_accessed=false`).
- Upstream M5 `MILESTONE_EXIT` gates (`DEP-121`, `DEP-122`, `DEP-123` covering full Vision M3 & RAG NTRS corpus datasets) remain independent `NOT_READY` pending external data/human sign-off.
