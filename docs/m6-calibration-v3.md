# M6 explicit-contrast calibration and conservative alternative

This is an independent offline method investigation. Historical `statistics`,
`b_compare`, V2 outputs and formal candidate tasks are unchanged. Nothing here
approves a formal run or estimates real model benefits.

## Contrast correction

Schema `m6-graph-hoeffding-1` explicitly stores treatment/reference edges:
A: columns 1–8 minus column 0; B: D1−D0, D2−D0, D3−D2, D4−D3.
`b_statistics.report` already adapts each pair to its actual reference before
calling `b_compare`; its report baseline is correct. The former joint simulator
instead used every treatment minus D0. Consequently the historical B 11.91%
FWER describes that different four-comparison family, not the preregistered one.
See the new B graph report for corrected results. V2 is retained as historical
evidence with this limitation, without changing its files.

Truth, usage ratios, null endpoint identification, intervals and power now all
use the same edges. Strong effects and resource multipliers accumulate along
the B graph. Probability clipping means D4−D3 can be far smaller than D1−D0;
strong labels do not promise a 15pp effect on every edge. At the deterministic
ceiling all quality effects are exactly zero. Null endpoint FWER counts accuracy
and usage nulls separately, even when the other endpoint is nonnull. Cells
without null endpoints have denominator zero. Unknown/missing observations block
both endpoints; blocked trials never count as covered or powered.

## New method and proof

Source: [Hoeffding (1963), Theorem 2](https://www.tandfonline.com/doi/full/10.1080/01621459.1963.10500830).
For fixed category-equal task weights w_i, let W_f be the sum of weights in
family f. Families are independent; dependence within a family is unrestricted,
including cross-category tasks, repeats and all variants. A paired accuracy
contrast has family contribution range of width 2 W_f. A usage mean bounded
by a **prespecified** U has family contribution range of width U W_f.

For k contrasts and v distinct variants, set
r = sqrt(sum_f W_f² log(2(k+v)/.05)/2).
Apply simultaneous two-sided intervals of radius 2r to each accuracy difference
and U r to each variant usage mean. Hoeffding plus the union bound gives
family coverage at least .95, without asymptotics, estimated standard errors or
bootstrap quantiles. Project usage mean rectangles to treatment/reference
ratios. A reference lower bound of zero produces an infinite ratio upper bound;
a zero reference upper bound produces lower bound zero. These cases cannot
support dual benefit. Shared families retain their complete weight rather than
being split by category. No assumption of independent contrasts is used.

The decision retains positive accuracy lower bound, point gain >= .05, usage
ratio upper bound < 1 and point ratio <= .90. This method can be extremely
conservative, especially for resource ratios. Low power is a failure of the
predeclared acceptance rule, not a reason to adjust constants after inspection.
A fixed .05 threshold is used; no simulation fitting occurred.

The 20000-token bound is valid for this synthetic generator (maximum 14400).
It is **not** an established bound for real parent+child trials. Observed maxima
cannot justify this assumption. A real run needs an enforced design bound or
another validated resource method; unbounded or unknown usage blocks use of
these intervals. The function rejects values outside its specified bound.

## Separate estimands

The conditional grid targets category-equal expected outcomes conditional on
the realized finite task probabilities and family slopes. The new bound applies
conditional on these probabilities if family outcome noise is independent.
The historical bootstrap resamples families and does not automatically acquire
conditional coverage from a population interpretation.

The population grid instead redraws independent family latent effects and
slopes at the fixed task/category/family incidence design. Its accuracy truth
integrates the clipped uniform random effects exactly by rectangular
inclusion/exclusion, separately from observed outcomes. Category offsets and
weights are fixed. This is a population of family effects at a fixed design,
not a population with random category counts, new family sizes or arbitrary
category composition. The same bound holds unconditionally because each fixed
family contribution remains independent and bounded. Conditional and population
truths are recorded in separate outputs with separate acceptance seed streams.
Generalizing beyond this design requires additional assumptions and validation.

## Frozen validation

Development tests use seed 72901. Conditional acceptance uses 910271 plus
predeclared track/copy offsets; population acceptance uses 1910271 plus offsets.
No development trial is entered into acceptance counts. Protocols record source
hashes before executing their grids. There are 2401 outer trials per cell.

Both tracks test independent-family copies 1, 2, 4; baselines .65, .85 and a
true deterministic ceiling; null, partial null, boundary and strong scenarios.
The conditional grid additionally checks explicit missing-quality and unknown
usage sentinels. Cross-category dependence is taken from actual frozen formal
metadata, with independent family random slopes and fixed category offsets.
This is not a claim to cover every dependence mechanism or informative missingness.

Acceptance: Wilson FWER upper <= .05; simultaneous coverage lower >= .95;
strong first-comparison complete-rule power lower >= .80. All power uses the
full dual-benefit rule. Power at the quality ceiling must be zero; no 80%
requirement applies there. All-comparison power is not reported by this new
method and must not be inferred from first-comparison power.

The conservative bound uses analytic finite-sample inequalities, so its inner
sampling count is zero: there is no numerical tail to stabilize. This is not
an approximation using fewer bootstrap draws. The corrected legacy diagnostic
uses 10000 draws and repeats a fixed first-100 outer subset at 50000 draws.
Those 100 trials diagnose numerical tails only, not high-precision error rates.

Run sequentially with bounded BLAS threads:

```sh
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 uv run --with numpy==2.5.5 python -m playbook.experiments.calibration_graph --legacy --output reports/m6-calibration-v3-b-graph
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 uv run --with numpy==2.5.5 python -m playbook.experiments.calibration_graph --output reports/m6-calibration-v3-bounded
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 uv run --with numpy==2.5.5 python -m playbook.experiments.calibration_population
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 uv run --with numpy==2.5.5 python -m playbook.experiments.calibration_graph_tail
```

Completed per-cell files preserve every outer event, denominator and truth
(where fixed). Resume reuses whole completed cells; interrupted partial cells
are recomputed. Protocol mismatch rejects changed code or configuration.
