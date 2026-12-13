# Corrected B contrast graph: old percentile method still fails

The four comparisons are D1−D0, D2−D0, D3−D2, D4−D3. The historical
V2 B numbers (including 11.91%) used D1/D2/D3/D4−D0 and must not be quoted
as calibration of the preregistered family. `b_statistics.report` itself already
uses the correct pair-specific baselines. Neither it nor V2 outputs were changed.

2401 outer trials per cell, 10000 joint family bootstrap draws, baseline .85,
80 formal task metadata entries, independent acceptance seed 910271 plus
fixed offsets. Actual generated probability differences and ratios are the truth.
The new generator uses fixed category offsets, family random effects and random
slopes; this is not a same-generator estimate of the isolated difference from
V2. Both the graph and scenario mechanisms are versioned in the source protocol.

| Scenario | Simultaneous coverage | Null endpoint FWER |
|---|---:|---:|
| Null | 2112/2401 = 87.96% | 289/2401 = 12.04% |
| Partial | 2126/2401 = 88.55% | 142/2401 = 5.91% |
| Boundary | 2074/2401 = 86.38% | unavailable: no null endpoints |
| Strong | 1890/2401 = 78.72% | 0/2147 datasets with a null endpoint |

Full Wilson intervals, first-rule power and raw per-outer events are in the cell
files. Under strong effects, accumulated clipping creates some exact quality
nulls, hence the FWER denominator differs. Missing quality and unknown usage
cells each block all 2401 trials and have zero inference denominator. These
sentinels test rejection, not missingness-adjusted inference.

Fixed first-100 outer trials, 10000 versus 50000 draws: covered counts are
89→88 (null), 80→80 (partial), 81→81 (boundary), 80→80 (strong). First-rule
power counts are 0→0, 100→100, 18→17, 100→100. Maximum rate shift is 1pp,
within the 3pp numerical stability criterion. Deeper tails do not repair coverage.
This diagnostic subset is not a second high-precision calibration.

Formal statistical inference remains blocked. See
[method and assumptions](../../docs/m6-calibration-v3.md) and the independent
bounded-method and population calibration directories for the conservative
alternative. No real LLM trials were run.

Cell files are compressed in `raw-outer.tar.gz`; `results.json` retains all
summaries. Extract the archive here before resuming. `tail.json` remains directly
readable. All 6 cells have 2401 planned outer trials; 4 complete-data cells
contribute 9604 coverage trials, and the 2 missingness cells contribute none.
