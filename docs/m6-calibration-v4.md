# M6 V4 paired-family studentization investigation

V4 is an independent offline investigation. V1–V3, candidates, shared runners
and real experiment decisions are unchanged. No usage ceiling or monetary/token
limit is introduced. The method has no resampling inner loop: t quantiles and
quadratic Fieller inversion are numerical analytical calculations.

## Method, estimand and assumptions

Let fixed category-equal task weights be w_i. For G independent families define
Z_fv = G sum_{i in f} w_i Y_iv. The point mean G^-1 sum Z_fv is exactly the
category-equal estimate. Each family carries all its categories, variants and
repeats together. For each actual edge a,b, accuracy uses D_f=Z_fa-Z_fb and
SE=sd(D)/sqrt(G). The interval is mean(D) ± t_(G-1,1-.05/(4k)) SE.
Resources apply the same construction to original arithmetic usage, with
paired difference Y-X tested against zero. They do not use logged usage.
Fieller inversion solves (mean(Y)-r mean(X))² <= t² Var(mean(Y)-r mean(X)),
including covariance. A denominator insufficiently separated from zero or a
nonbounded quadratic yields the conservative envelope [0,infinity). An
empirically zero variance yields uninformative intervals, never evidence for a
generalizable perfect effect. Decisions require accuracy lower >0, point gain
>=5pp, ratio upper <1, arithmetic mean ratio <=.90 and the paired resource test.
Bonferroni allocates .05 across 2k two-sided endpoints (k=8 A, k=4 B); dependence
between edges is allowed. The extra resource test only restricts decisions.

Primary sources: [NIST's dependent ratio treatment](https://www.nist.gov/publications/uncertainty-calculation-ratio-dependent-measurements)
and [NIST Fieller formulas](https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/ratimean.htm).
For cluster asymptotics see [Cameron and Miller's author manuscript](https://cameron.econ.ucdavis.edu/research/Cameron_Miller_Cluster_Robust_October152013.pdf).
[Ibragimov and Müller](https://www.tandfonline.com/doi/abs/10.1198/jbes.2009.08046)
requires approximately independent Gaussian group estimates for its finite-group
argument. Our bounded, small family accuracy contributions are not Gaussian;
using G-1 degrees of freedom here is an asymptotic working approximation, not
an application of an exact finite-group theorem. Bonferroni cannot repair
invalid marginal intervals. Finite variance, independent families, no dominant
family and a suitable family CLT are necessary working assumptions. With
heterogeneous expected raw contributions the sample variance also includes
between-mean dispersion, generally conservative asymptotically; this does not
establish finite-sample validity. Heavy tails may converge slowly. There is no
uniform guarantee over arbitrary unbounded heavy-tailed usage distributions.

The simulation target is a population of fresh independent family latent effects
at the frozen task/category/family incidence design. Exact integrated clipped
accuracy truth comes from V3's population oracle. This is neither a random
category design nor a validation for arbitrary future tasks. Conditional fixed
realized-family effects are a distinct estimand and are not claimed calibrated.

## Frozen screen and validation

One prespecified method only, no fitted multiplicity constants. Development seed
472901 uses 80 outer draws per cell. It showed strong-scenario power and uncertain
null error (including 8/80 in one cell); independent acceptance is required to
resolve that warning, not permission to call the method calibrated. Acceptance
seed 4910271 uses 2401 per cell. Both grids include A/B, copies 1/2/4, baseline
.65/.85/true deterministic ceiling, null/partial/boundary/strong. The second
resource mechanism multiplies each family by common and variant-specific
Pareto(3) factors normalized to expectation one: unbounded usage, finite variance,
without an artificial cap. Family slopes are heterogeneous as in V3.

Each cell saves all outer coverage/error indicators and per-edge full-rule power,
exact post-clipping effect sizes, ratios, family count and Wilson Monte Carlo
intervals. These are hypothetical generator effects, not measured LLM gains.
A/B reuse V3's actual graphs: A columns 1–8 versus 0; B 1–0, 2–0, 3–2, 4–3.
Ceiling edges and effects below the 5pp practical threshold cannot be required
to attain 80% complete-rule power. Point thresholds exactly on a boundary also
need not reach 80%.

Acceptance requires each proposed setting's null FWER Wilson upper <=.05,
simultaneous coverage Wilson lower >=.95, and each eligible strong edge's
complete-rule power Wilson lower >=.80. All corresponding null and partial-null
cells must be checked; failures forbid a blanket recommendation. There is zero
inner Monte Carlo error; scipy t quantiles replace a bootstrap quantile estimate.
No large bootstrap grid or observed-tail constant fitting occurs.

```sh
OPENBLAS_NUM_THREADS=1 uv run --with numpy --with scipy python -m playbook.experiments.calibration_studentized --development --n 80 --output reports/m6-calibration-v4-development
OPENBLAS_NUM_THREADS=1 uv run --with numpy --with scipy python -m playbook.experiments.calibration_studentized --n 2401 --output reports/m6-calibration-v4
```

Copies mean genuinely new independent families with the original incidence
pattern, not extra repeated runs of existing questions: A 51/102/204 families,
B 20/40/80. Any sample requirement inferred here is conditional on the specified
mechanisms and effects; it is not a guarantee from sample count alone.

## Completed result and next step

144 acceptance cells completed (345,744 outer experiments), independently of
11,520 development experiments. See `reports/m6-calibration-v4/decisions.json`
and the generated README for every setting. For A, under the light resource
mechanism at both .65/.85 baselines, 102 families (51 new) pass these criteria;
under Pareto(3) resources, 204 (153 new) pass at both baselines. These are
mechanism-specific minima among tested sizes, not universal requirements.
At A/.65/light/204 the Monte Carlo bound narrowly fails despite the 102 setting
passing; do not infer monotone certification or cherry-pick a universal sample
size. No tested A size passes every resource/baseline setting simultaneously.
No B setting passes the complete criteria through 80 independent families
(60 new). B/.65 strong final edge has actual gain near 5pp after clipping and
has weak full-rule power; B/.85 later edges are below the practical threshold.
Its light-resource null/coverage failures also prevent certification, even
where power is high. The deterministic ceiling is retained in the full grid,
with broad degenerate-quality intervals and no quality improvement claims.

There is no recommended joint A+B formal setting from this investigation.
A's passing settings are conditional evidence only; B's required independent
family count remains undetermined, not automatically “more than 80 suffices”.
The next statistical work must address B's marginal coverage mechanism and
validate a separately justified method on new development and acceptance seeds;
merely expanding the same grid or changing Bonferroni constants from these
observations is not justified. Any real study must explicitly choose its
population estimand, effect sizes and resource-tail assumptions first.

The exact executed source is saved alongside each protocol (matching its hash).
The final source has only a type annotation and a defensive pre-loop
initialization added; numerical logic is identical. Environment and dependency/
metadata hashes are recorded. Original per-outer cells are in `raw-outer.tar.gz`;
individual JSON files retain truth and summaries. No live LLM calls occurred.
