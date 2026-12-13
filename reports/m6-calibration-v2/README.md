# M6 joint calibration V2 — failed calibration; formal inference blocked

16 cells × 2401 outer replicates × 10000 bootstrap draws. Main elapsed 918.83s; fixed 800-replicate 50000-draw tail diagnostic 68.16s. Sequential, BLAS threads=1; offline, no LLM calls. Worst-case outer MC95 half-width ≈2pp.

All intervals below are 95% Wilson Monte Carlo intervals; they are not bootstrap confidence intervals. Endpoint FWER is the empirical event that at least one truly null endpoint interval excludes its truth across all 8/4 comparisons. Dual false claims are separately counted. Partial null alternates strong and exact-null variants.

| Track/scenario/copies | Completed / planned | Null endpoint FWER | Simultaneous coverage | First-comparison complete-rule power |
|---|---:|---|---|---|
| A/boundary/1 | 2401/2401 | — (no tested null endpoints) | 93.13% [92.05, 94.07] (n=2401) | 17.41% [15.95, 18.98] (n=2401) |
| A/missing/1 | 17/2401 | — (no tested null endpoints) | 94.12% [73.02, 98.95] (n=17) | 100.00% [81.57, 100.00] (n=17) |
| A/null/1 | 2401/2401 | 7.71% [6.70, 8.84] (n=2401) | 92.29% [91.16, 93.30] (n=2401) | 0.00% [0.00, 0.16] (n=2401) |
| A/partial/1 | 2401/2401 | 4.41% [3.66, 5.31] (n=2401) | 93.46% [92.40, 94.38] (n=2401) | 100.00% [99.84, 100.00] (n=2401) |
| A/strong/1 | 2401/2401 | — (no tested null endpoints) | 95.04% [94.10, 95.84] (n=2401) | 100.00% [99.84, 100.00] (n=2401) |
| A/strong/2 | 2401/2401 | — (no tested null endpoints) | 96.13% [95.28, 96.83] (n=2401) | 100.00% [99.84, 100.00] (n=2401) |
| A/strong/4 | 2401/2401 | — (no tested null endpoints) | 97.00% [96.24, 97.61] (n=2401) | 100.00% [99.84, 100.00] (n=2401) |
| A/usage/1 | 0/2401 | — (no tested null endpoints) | unavailable (n=0) | unavailable (n=0) |
| B/boundary/1 | 2401/2401 | — (no tested null endpoints) | 87.96% [86.60, 89.20] (n=2401) | 15.58% [14.18, 17.08] (n=2401) |
| B/missing/1 | 401/2401 | — (no tested null endpoints) | 88.28% [84.76, 91.07] (n=401) | 100.00% [99.05, 100.00] (n=401) |
| B/null/1 | 2401/2401 | 11.91% [10.68, 13.27] (n=2401) | 88.09% [86.73, 89.32] (n=2401) | 0.00% [0.00, 0.16] (n=2401) |
| B/partial/1 | 2401/2401 | 7.16% [6.20, 8.27] (n=2401) | 88.50% [87.17, 89.72] (n=2401) | 99.92% [99.70, 99.98] (n=2401) |
| B/strong/1 | 2401/2401 | — (no tested null endpoints) | 90.17% [88.92, 91.30] (n=2401) | 99.92% [99.70, 99.98] (n=2401) |
| B/strong/2 | 2401/2401 | — (no tested null endpoints) | 94.09% [93.07, 94.96] (n=2401) | 100.00% [99.84, 100.00] (n=2401) |
| B/strong/4 | 2401/2401 | — (no tested null endpoints) | 95.21% [94.28, 95.99] (n=2401) | 100.00% [99.84, 100.00] (n=2401) |
| B/usage/1 | 0/2401 | — (no tested null endpoints) | unavailable (n=0) | unavailable (n=0) |

All complete global-null and partial-null datasets had zero full dual-benefit false claims (0/2401; MC95 upper 0.160% per track/scenario). This does not repair simultaneous endpoint coverage. Unknown/missing blocks are excluded from coverage and power denominators, never credited as successes. Missing is MNAR task-level marking, not a calibration of available-case inference.

## Prespecified acceptance and interpretation

FWER Wilson upper <=5%; simultaneous coverage Wilson lower >=95%; strong-alternative first-comparison power Wilson lower >=80%; tail power rate shift <=3pp. Standards were recorded before high-precision execution and were not fitted to outcomes. Boundary power has no 80% requirement.

Power alone: minimum tested copies=1 for both tracks. No validated minimum sample recommendation exists: both tracks fail global-null FWER; copies2/4 strong-effect runs cannot validate their untested null behavior. Strong coverage improves with independent-family copies, but that is not a replacement for null calibration at each intended design.

## Tail diagnostic and localization

| Track/scenario | Accuracy any miss /100 | Token any miss /100 | Covered /100 | First-power rate change |
|---|---:|---:|---:|---:|
| A/null | 2 | 2 | 96 | 0.00% |
| A/partial | 1 | 2 | 97 | 0.00% |
| A/boundary | 3 | 2 | 96 | 0.00% |
| A/strong | 0 | 2 | 98 | 0.00% |
| B/null | 6 | 8 | 86 | 0.00% |
| B/partial | 7 | 8 | 85 | 0.00% |
| B/boundary | 4 | 8 | 89 | 0.00% |
| B/strong | 4 | 8 | 88 | 0.00% |

All fixed-subsample power changes were zero; the numerical stability criterion passes. This 100-replicate diagnostic is not an independent high-precision error-rate experiment. At 50000 draws, B still misses both accuracy and resource estimands: undercoverage is not removed by a deeper bootstrap tail. Bonferroni allocation controls the family only when individual endpoint intervals are calibrated; the current small-family percentile intervals fail that requirement. Sparse paired Bernoulli contrasts and small-family ratio intervals are plausible contributors. These simulations locate failure in the frozen interval procedure; they do not prove a unique mechanism or a guaranteed correction.

Candidate repair: introduce a new statistics schema with null-centered/studentized paired global-family contrasts, finite-family calibration and a joint max-statistic critical value (including the resource ratio, potentially on log scale). Preserve category weights and synchronous families. Validate again on this frozen grid, on null copies2/4, ceiling and category-heterogeneous stress grids, plus independent seeds before any formal inference. Do not silently change the old implementation or judge.

## Exact estimands and limitations

Conditional on each simulated finite task set, quality truth is the category-equal average of clipped treatment-minus-baseline probabilities, including family-by-variant random slopes. It is not the nominal delta. Resource truth is the analytic ratio of expected usage: shared integer baseline U{8000,...,12000}, independent mean-one .8/1.2 multipliers and fixed scale. These are hypothetical mechanisms, not fitted model gains. Conditional finite-task coverage does not establish superpopulation family-effect coverage. Only baseline .85 is high-precision calibrated here; real ceiling and other baselines need additional stress validation. Family slopes affect accuracy; resource noise is paired through the common baseline usage. Available-case MNAR estimands are not claimed.

## Reproduction and recovery

Runtime requires NumPy, deliberately not added to shared dependency files. Run:

```bash
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 uv run --with numpy==2.5.5 python -m playbook.experiments.calibration_joint
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 uv run --with numpy==2.5.5 python -m playbook.experiments.calibration_tail
tar -xzf reports/m6-calibration-v2/raw-outer.tar.gz -C reports/m6-calibration-v2
```

Recover raw outer files before resuming: completed files are reused, incomplete files are atomically replaced, and frozen configuration mismatch raises. Each raw record retains realized truths, events, completion and blocked counts. `raw-outer.tar.gz` contains 38416 raw outer records; per-cell configuration and summaries, aggregate results, protocol source/input hashes, and tail records remain uncompressed. `numerical-initial.tar.gz` preserves the interrupted initial vectorized diagnostic, excluded from final conclusions. Legacy reports/m6-calibration remains unchanged.

## Checks and formal-run prerequisites

Ruff, format, Pyright: pass. Offline tests: 796 passed; build: source and wheel pass. Fixed-input tests verify null/target/strong intervals and complete decisions against both original comparisons. Strict-zero matrix roundoff was corrected before final rerun; thresholds and quantile indices remain frozen.

Formal run remains blocked pending a versioned statistical-method repair and successful joint calibration, independent review of the conditional estimand and broader stress mechanisms, calibration of nulls at any proposed larger family count, and the parent workflow’s task/prompts/input/implementation freeze and operational checks. No formal candidate tasks, historical statistics or historical reports were changed.
