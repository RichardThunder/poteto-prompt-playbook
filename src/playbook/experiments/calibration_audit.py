"""V4 diagnostic decomposition; unchanged estimator, independent audit seed."""

import json
from pathlib import Path
from typing import Any

import numpy as np  # type: ignore[import-not-found]
from scipy.stats import qmc, t  # type: ignore[import-not-found]

from playbook.experiments.calibration import metadata, wilson
from playbook.experiments.calibration_graph import graph
from playbook.experiments.calibration_population import truth
from playbook.experiments.calibration_studentized import intervals, simulate


def integrated(track: str, scenario: str, baseline: float) -> Any:
    """Independent Sobol integration with sequential clipping, including every edge."""
    edges = graph(track)
    z = qmc.Sobol(len(edges) + 1, scramble=True, seed=819321).random_base2(20)
    means = np.zeros(len(edges) + 1)
    for category in (-0.03, 0.03):
        p = np.zeros((len(z), len(means)))
        p[:, 0] = np.clip(baseline + category + (z[:, 0] - 0.5) * 0.16, 0, 1)
        for j, (a, b) in enumerate(edges):
            active = scenario != "null" and (scenario != "partial" or j % 2 == 0)
            delta = 0.05 if scenario == "boundary" else 0.15
            p[:, a] = np.clip(p[:, b] + (delta + (z[:, j + 1] - 0.5) * 0.08) * active, 0, 1)
        if baseline == 1:
            p[:] = 1
        means += p.mean(axis=0) / 2
    return np.array([means[a] - means[b] for a, b in edges])


def main() -> None:
    """Audit B light mechanism only, without rerunning the full historical grid."""
    out = Path("reports/m6-calibration-v4-audit")
    out.mkdir(exist_ok=True)
    records = []
    for copies in (1, 2, 4):
        tasks = metadata(Path("datasets/m6/delegation-formal.json"), copies)
        for baseline in (0.65, 0.85, 1):
            for scenario in ("null", "partial", "boundary", "strong"):
                target = truth("B", scenario, baseline, 2)
                oracle = integrated("B", scenario, baseline)
                am, tm, low, high, power = [], [], [], [], []
                ratios = np.ones(4)
                for i in range(2401):
                    a, u, ratios = simulate(
                        tasks,
                        "B",
                        scenario,
                        baseline,
                        np.random.default_rng(8293011 + copies * 100000 + i),
                        False,
                    )
                    ai, ti, dual = intervals(tasks, a, u, "B")
                    low.append(ai[0] > target + 1e-12)
                    high.append(ai[1] < target - 1e-12)
                    am.append(low[-1] | high[-1])
                    tm.append((ti[0] > ratios + 1e-12) | (ti[1] < ratios - 1e-12))
                    power.append(dual)
                aa, tt = np.array(am), np.array(tm)
                covered = ~(aa | tt).any(axis=1)
                records.append(
                    dict(
                        copies=copies,
                        baseline=baseline,
                        scenario=scenario,
                        truth=target.tolist(),
                        integrated=oracle.tolist(),
                        max_oracle_error=float(np.max(np.abs(target - oracle))),
                        accuracy_miss=aa.sum(axis=0).tolist(),
                        accuracy_lower_miss=np.array(low).sum(axis=0).tolist(),
                        accuracy_upper_miss=np.array(high).sum(axis=0).tolist(),
                        resource_miss=tt.sum(axis=0).tolist(),
                        power=np.array(power).sum(axis=0).tolist(),
                        dual_eligible=((target > 0.05 + 1e-6) & (ratios < 0.9)).tolist(),
                        coverage=int(covered.sum()),
                        mc95=wilson(int(covered.sum()), 2401),
                    )
                )
    (out / "audit.json").write_text(
        json.dumps(
            dict(
                seed=8293011,
                n=2401,
                unchanged_method=True,
                nominal_endpoint_tail=0.05 / 16,
                t_critical={str(n): float(t.ppf(1 - 0.05 / 16, n - 1)) for n in (20, 40, 80)},
                cells=records,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
