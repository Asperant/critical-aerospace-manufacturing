# M2 Tardiness Cohort Leakage & Synthetic-Cohort Limitations Audit

- **Work Package:** `WP-ML-006` (`m2-tardiness-run-20261227`)
- **DatasetVersion:** `m2-history-v3:7d164a4209bc9651d6b598e5d5bdba3842a0c4a475c1989a1ba8158cda07186a`

## 1. Point-in-Time & Lineage Leakage Audit
- **Feature cutoff (`decision_tick`):** First `DISPATCH_STARTED` tick of each lot.
- **Features:**
  - `elapsed_since_release = decision_tick - release_tick` (`OBSERVED_OPERATIONAL`, `observed_at = decision_tick`).
  - `nominal_remaining_work` (`ACTIVE_SCHEDULE`, derived from route spec prior to execution).
- **Due date (`due_date`, `due_date_known_at`):** Bound from `LOT_RELEASED.event.attributes.due_at` with `due_date_known_at = release_tick = 0 <= decision_tick`. Zero future outcome or Oracle fields enter features or due-date binding.
- **Split isolation:** `m2_lineage_groups_for_history_v3_exports` assigns each disjoint `(order, lot, component)` lineage to exactly one of `TRAIN` (60), `VALIDATION` (12), `CAL` (24), or `TEST` (24). `FINAL` is sealed and unaccessed.

## 2. Why `tardiness_brier_score = 0.0` and `tardiness_pr_auc = 1.0` Occur
- **Deterministic fixed-duration simulator:** In `core_history_scenario.py`, every visit executes a fixed deterministic duration (`CORE_BOUND_HISTORY_OPERATION_TICKS = 4`, 2 visits = 8 ticks) with zero stochastic processing-time variance across seeds.
- **Wide due-date margin:** Lot 1 has `tight_due_at = 8` (always tardy when delayed or exact boundary) while Lots 2–3 have `slack_due_at = 30` (never tardy).
- **Consequence:** Residual intervals from `M2IntervalCalibrator` (`coverage_level = 0.8`) do not straddle the `due_at` threshold on `TEST`, yielding `tardiness_risk` in `{0.0, 1.0}` and `brier = 0.0, pr_auc = 1.0`.
- **Conclusion:** This is a **synthetic-cohort determinism limitation**, not label leakage. These metrics must not be presented as factory generalization evidence.
