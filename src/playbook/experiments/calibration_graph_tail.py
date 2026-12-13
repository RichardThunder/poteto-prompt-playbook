"""Fixed first-100 outer B graph tail diagnostic; bounded method is draw-free."""

import json
from pathlib import Path

import numpy as np  # type: ignore[import-not-found]

from playbook.experiments.calibration import metadata
from playbook.experiments.calibration_graph import generate, graph, percentile, point_weights
from playbook.experiments.calibration_joint import weights


def main() -> None:
    """Compare identical outer samples with 10000 and 50000 inner draws."""
    tasks = metadata(Path("datasets/m6/delegation-formal.json"))
    pw = point_weights(tasks)
    records = []
    for scenario in ("null", "partial", "boundary", "strong"):
        for i in range(100):
            rng = np.random.default_rng(910271 + i + 100000 + 1000000)
            a, t, truth, ratios = generate(tasks, "B", scenario, 0.85, rng)
            w = weights(tasks, 50000, rng)
            for draws in (10000, 50000):
                ai, ti = percentile(w[:draws], a, t, "B")
                x, y = graph("B")[0]
                dual = bool(
                    ai[0, 0] > 0
                    and pw @ (a[:, x] - a[:, y]) >= 0.05
                    and ti[1, 0] < 1
                    and pw @ t[:, x] / (pw @ t[:, y]) <= 0.9
                )
                records.append(
                    dict(
                        scenario=scenario,
                        iteration=i,
                        draws=draws,
                        covered=bool(
                            np.all(
                                (ai[0] <= truth + 1e-12)
                                & (ai[1] >= truth - 1e-12)
                                & (ti[0] <= ratios + 1e-12)
                                & (ti[1] >= ratios - 1e-12)
                            )
                        ),
                        first_power=dual,
                    )
                )
    Path("reports/m6-calibration-v3-b-graph/tail.json").write_text(
        json.dumps(records, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
