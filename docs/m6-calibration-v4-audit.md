# V4 numerical audit and formal protocol candidate

This is a diagnostic follow-up, not a fifth method or a formal-study launch.
Historical results, datasets, runners and estimator are unchanged.

## Independent numerical evidence

`calibration_audit.py` integrates the generator independently using scrambled
Sobol points (2^20, seed 819321), sequential clipping and independently assigned
edge increments. It does not use the oracle's inclusion/exclusion formula.
Across B's 12 baseline/scenario combinations, the maximum absolute difference
from exact population truth is 6.19e-8. Analytic uniform clipping special cases
are regression-tested. B has two equally weighted categories; its task and
family incidence is read unchanged from the formal candidate. The generator
has fixed category offsets, fresh independent uniform family intercepts and
edge slopes, no task offset, and three Bernoulli repeats. The older calibration
module's task-offset mechanism is different and is not this oracle's target.
Positive increments make sequential upper clipping equivalent to clipping the
cumulative increment once; this equivalence would fail with negative increments.
Baseline=1 explicitly overrides all probabilities to one in both implementations.

Independent seed 8293011, 2401 outer draws per cell, 36 B light-resource cells
are in `reports/m6-calibration-v4-audit/audit.json`. All four edges have separate
accuracy/resource miss counts and accuracy lower/upper-tail counts. These are
new diagnostics, not a replacement for historical acceptance. No estimator bug
was found. In particular, null coverage is around .95 in this independent run;
there is no evidence of a universal .91 null limit. Strong ceiling-adjacent
quality effects are a distinct problem: at baseline .85, D3-D2 misses truth
67/78/49 times at 20/40/80 families, almost entirely because its upper limit is
too low (66/78/48). Nominal two-sided endpoint miss probability is .00625,
or about 15/2401. This is materially larger, not merely failed certification.
At 40 families the strong joint coverage is 2238/2401=.9321. Resource misses
remain roughly at their allocated rate, with 10–23 misses per endpoint in that
cell. Strong .65's last edge also shows an asymmetric upper-tail problem.

The quality differences are sparse and skewed near clipping: realized samples
with few successes have both a low estimated mean and low estimated standard
error. A symmetric studentized interval can then underestimate the upper tail.
The persistent directional miss counts support this mechanism; they do not
prove its behavior for other populations. Adding families within 20–80 does
not remove the observed issue reliably. No constant was tuned and no new
method is recommended.

## Formula audit

For independent family contributions Z_f=G sum_i(w_i Y_i), SE squared is sample
variance(Z)/G. Unequal category/task counts are inside the frozen weights;
shared families remain one vector across all strata. If family means differ,
the expected variance estimate includes sum_f(mu_f-mu_bar)^2/[G(G-1)], in
addition to sum_f Var(Z_f)/G^2. That extra nonnegative term can be conservative,
but cannot make sparse nonnormal finite-sample t tails exact.

Fieller uses reference X and treatment Y, including their covariance; evaluating
its quadratic at true r is the studentized test of Y-rX. The denominator and
negative/disconnected sets are conservatively enveloped. Resource base usage
has mean 10000, independent multipliers have mean one, and edge scales multiply
along B's graph, so the arithmetic population ratios equal the edge scales.
The Pareto multipliers also have mean one, but this audit does not recertify
heavy-resource coverage. Zero empirical variance returns broad intervals; it
never certifies an exact population effect. A has eight edges and B four;
the two-sided tail allocation is .05/(4k), totaling .05 over 2k endpoints.
Bonferroni needs valid marginal tails; the measured upper-tail excess shows
that the working t approximation does not supply them in these cells.

## Acceptance interpretation and proposed executable decision contract

Keep historical acceptance criteria as recorded. A Wilson lower bound >=.95
requires conservative coverage headroom: a calibrated .95 method will usually
not certify at finite Monte Carlo size. Report three states: certified when the
lower bound >=.95; contradicted at this precision when the upper bound <.95;
otherwise unresolved. A .949 point estimate alone is not proof of invalidity.
Cells share random-number seeds; cell counts must not be pooled as independent
replications. Report both tails, all edges and Monte Carlo intervals.

Before a real freeze, select and hash the estimand, family sampling design,
comparisons, multiplicity allocation, NI margin and missing-data rule. The
original dual-benefit rule remains accuracy lower>0, point gain>=.05,
resource upper<1 and point ratio<=.90 (plus the paired resource test).
The separate resource-optimization track uses the already preregistered NI
margin of .02 (as implemented in b_compare.py), accuracy lower>-.02,
resource upper<1 and point ratio<=.90.
D3-D2/D4-D3 are natural candidates for that track; never relabel NI as dual
benefit. Each edge can return success, negative evidence or unresolved. Formal
execution need not force proof of gain, but population confidence claims need
a justified interval procedure. The current V4 population approximation is not
approved for blanket B claims. Fixed-question descriptive paired effects remain
reportable as such, with no invented population coverage.

For .65 strong, the last true gain is .05619545, close to the .05 point threshold;
at .85 it is .00005208, and D3-D2 is .02442708. These are ineligible for a uniform
80% dual-benefit power demand at .85. Boundary .65's last gain is actually
.049998764 after clipping. Numerical tolerances must not turn it into a strictly
eligible effect. The audit records strict eligibility separately from rule power.

## Applicability checklist for the final decision

- Task-set claim: fixed actual tasks, fixed category weights, paired repeats;
  repeat variability does not create new independent task families.
- Population claim: independently sampled families, an explicit target family
  population, no dominant family, justified tail assumptions and adequate
  calibration. Current curated 80 questions/20 families alone establish none of
  these sampling assumptions.
- Copies in simulation represent genuinely new independent families, not renamed
  questions or extra runs. Real additions require mechanism and leakage review.
- Report category coverage, family incidence and development/formal separation;
  shared skills alone are not leakage, shared end-to-end templates may be.
- Keep unknown/incomplete outcomes blocked; report ceilings, actual clipped
  effects, NI and dual-benefit decisions separately. No real formal matrix or
  live LLM calls were made. Parent acceptance must choose the final protocol.

Reproduce: `OPENBLAS_NUM_THREADS=1 uv run --with numpy --with scipy python -m playbook.experiments.calibration_audit`.
