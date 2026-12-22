# WP-ML-002 Stiehl M1 benchmark

**Run revision:** `a6609bd79a8e3bd81b3393c5eed6c414bf8053fa`  
**Machine-readable results:** `STIEHL-M1-BENCHMARK-2026-12-22.json`  
**Source:** [Mendeley Data, version 3](https://data.mendeley.com/datasets/zpxs87bjt8/3), DOI `10.17632/zpxs87bjt8.3`, CC BY 4.0. This is open experimental milling data, not aerospace-factory data.

## Frozen dataset and split

- Archive SHA-256: `86b7729f4b618188d6ac4fb9d9545d810b9d192689901078735ab9d94798138a`
- Source `filelist.csv` SHA-256: `a9d974cdadf6a00a847dd8ac05bd6ef65a08f927e32fa7356b3ae982f896b5cb`
- Dataset version: `m1-stiehl-milling-v3:sha256:86b7729f4b618188d6ac4fb9d9545d810b9d192689901078735ab9d94798138a:filelist:a9d974cdadf6a00a847dd8ac05bd6ef65a08f927e32fa7356b3ae982f896b5cb`
- Examples: 6,337; split groups: 9 physical machine/tool trajectories.
- Frozen split: TRAIN tools 1, 4, 7; VALIDATION tools 2, 5, 8; TEST tools 3, 6, 9. Each partition contains one held-out tool per machine. Split manifest SHA-256: `ba83d4c48ff82862b31a77fcbfa3edccbc7fad0514f568cab795ec97915c721a`.
- Features use cumulative contact time and mean, standard deviation, and RMS of the current run’s three force-sensor axes. Wear labels are used only for the future VB ≥ 150 μm target; they are not model inputs. The source paper describes wear labels interpolated between microscopy measurements, so threshold times are estimates.
- Horizons are 60, 300, and 900 seconds of accumulated contact time. Rows without sufficient follow-up are counted as censored and excluded from labeled metrics.

## Test partition results

The reference is B0, a historical event prior calibrated on VALIDATION. B2 is the deterministic logistic baseline, also calibrated on VALIDATION. PR-AUC, Brier score, and calibration error are reported separately. `Recall@FA≤0.1` uses the repository’s threshold sweep with a maximum of 0.1 false alarms per milling run; the operating-point false-alarm rate below is at the fixed probability threshold 0.5.

| Horizon | Labeled (+ / −), censored | B0 PR-AUC | B2 PR-AUC | B0 Brier | B2 Brier | B0 calibration error | B2 calibration error | B2 Recall@FA≤0.1 | B2 FA/run at 0.5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 60 s | 2,128 (22 / 2,106), 13 | 0.0103 | 0.0791 | 0.01025 | 0.00970 | 0.00452 | 0.00688 | 0.545 | 0.000 |
| 300 s | 2,084 (104 / 1,980), 57 | 0.0499 | 0.2771 | 0.04802 | 0.04798 | 0.02457 | 0.05202 | 0.481 | 0.0217 |
| 900 s | 1,976 (315 / 1,661), 165 | 0.1594 | 0.7112 | 0.13878 | 0.06661 | 0.06912 | 0.05463 | 0.870 | 0.0777 |

B2 improves PR-AUC at all three horizons. Calibration error is worse than B0 at 60 and 300 seconds and better at 900 seconds; the results do not support a blanket calibration-improvement claim. At the fixed 0.5 threshold, B2 has no detected 60-second events; its nonzero `Recall@FA≤0.1` comes from a different threshold selected by the evaluation sweep. These are exploratory benchmark results, not a model promotion decision.

## Package and reproduction

The calibrated three-horizon ModelPackage round-tripped through `load_m1_model_package` with the expected digest. Model version: `m1-stiehl-v3-logistic-research-v1`; package SHA-256: `623ea305745938121a97d1f27035e446c6d7e3e32237306c6c968bc137c2db28`; model artifact SHA-256: `80cba3478854284ac5b5d7fc15b9e7954c3fe4166e3b6414723786ad0cd655ef`. The model manifest and artifact are retained under `/srv/ailab/workspaces/asrin/tmp/wp-ml002-stiehl-v3-a6609bd7/` and are not committed.

Reproduction command (after downloading and extracting the pinned source archive):

```bash
cap-disk-tmp cap-heavy-run env PYTHONPATH=services/ai-intelligence/src \
  uv run --project ci --locked python \
  services/ai-intelligence/scripts/train_m1_stiehl_v3.py \
  --archive /srv/ailab/workspaces/asrin/tmp/milling-tool-wear-zpxs87bjt8-v3.zip \
  --extraction-root /srv/ailab/workspaces/asrin/tmp/milling-tool-wear-zpxs87bjt8-v3 \
  --output-dir /srv/ailab/workspaces/asrin/tmp/wp-ml002-stiehl-v3-a6609bd7
```

## Limits

Only three independent tools are in the test partition. Run-level observations within each tool are correlated, so these metrics do not provide broad tool or machine generalization evidence; confidence intervals and a cluster-level statistical analysis were not produced. The 60-second horizon has only 22 positive test rows. The threshold crossing is derived from interpolated wear labels, and the 150 μm cutoff is this benchmark’s target definition. No aerospace, factory, runtime, MLflow, or integrated scheduling acceptance is implied. Training and evaluation made no deployment or promotion decision.
