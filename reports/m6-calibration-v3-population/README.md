# Population-family validation: conservative coverage, no useful power

72 cells × 2401 outer trials = 172872 independent population trials. Both
tracks, copies 1/2/4, baselines .65/.85/deterministic ceiling, and
null/partial/boundary/strong are complete. All cells cover 2401/2401 (Wilson
lower 99.8403%); all cells with null endpoints have zero endpoint errors
(Wilson upper 0.1597%). Every first-comparison dual-benefit power count is zero
(Wilson upper 0.1597%). This fails the non-ceiling strong-power requirement.
No tested sample count is accepted for formal benefit inference.

Unlike the conditional grid, accuracy truth integrates independent uniform
family effects and slopes analytically, with clipping, before generating trial
outcomes. The inclusion/exclusion oracle has separate development-seed checks
against closed-form cases and numerical integration. Acceptance seeds differ
from both development and conditional validation. Family/category incidence,
category offsets and weights remain fixed: random category composition, random
family sizes, shared dependence across distinct families and unbounded usage
are outside this validation. This is not evidence of unconditional validity
under arbitrary real-world family populations.

`results.json` gives per-cell counts/denominators. `raw-outer.tar.gz` preserves
all event records and exact population truth vectors. Extract it here before
resuming. `protocol.json` records method and oracle hashes, independent seed and
support bound. All intervals use the analytic bounded-family method, with zero
inner draws. See [full method](../../docs/m6-calibration-v3.md).
