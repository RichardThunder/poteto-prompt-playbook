# Conservative bounded-family method: coverage passes, power fails

**Formal inference is not acceptable with this method at any tested sample size.**
The interval construction controls errors under its stated assumptions, but does
not meet the preregistered power criterion. It is a completed negative result,
not a recommendation to proceed or a request to weaken the acceptance threshold.

108 cells × 2401 outer trials = 259308 trials: both tracks; independent-family
copies 1, 2, 4; baselines .65, .85, deterministic 1; null, partial, boundary,
strong, missing quality and unknown usage. All 72 complete-data cells have
2401/2401 simultaneous coverage (Wilson lower 99.8403%); every cell with null
endpoints has zero endpoint errors (Wilson upper 0.1597%). All first-comparison
dual-benefit power counts are 0/2401 (Wilson upper 0.1597%), including every
strong-effect non-ceiling cell. Thus error and coverage requirements pass while
power fails. Results are per-cell; no pooled rate is used for acceptance.

The 36 unknown/missing cells each block 2401/2401 trials, with inference
denominator zero. Their placeholder Wilson [0,1] is unavailable evidence,
not a coverage result. Quality and usage unknown sentinels are explicitly
rejected by the interval function. They do not validate available-case inference.

The mathematical finite-sample bound uses no inner Monte Carlo draws. Tail
stability is exact with respect to draw count, not an empirical bootstrap claim.
Family weights sum across categories synchronously; categories retain equal
weights. The method permits arbitrary dependence within each family and needs
independence across families. Its conservatism and its prespecified 20000-token
synthetic support bound are material limitations. Real LLM usage has no such
validated design bound yet, so this cannot be silently connected to the runner.

[Method, assumptions, formula, protocol and commands](../../docs/m6-calibration-v3.md).
`results.json` contains every cell summary and denominator; `raw-outer.tar.gz`
contains every per-outer event. Conditional truths can be regenerated exactly
from protocol seeds, iteration order, frozen metadata and source. The archive
and protocol are kept separate so summaries are reviewable. Before resuming,
extract `raw-outer.tar.gz` into this directory; otherwise the CLI recomputes cells.

Independent population validation is in `../m6-calibration-v3-population`;
corrected B percentile failure evidence is in `../m6-calibration-v3-b-graph`.
All final calibration grids use the optimized source hash. Interrupted runs
and pre-vectorization B evidence are retained locally under ignored
`data/raw/m6-calibration-v3-interrupted`, excluded from final summaries.

Ruff, formatting, Pyright, 800 offline tests and source/wheel build are required
for the accompanying commit. No LLM calls, candidate edits, runner edits or
changes to historical statistics/report files were made.
