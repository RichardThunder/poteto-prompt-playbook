"""Fixed first-100 outer replicate tail and endpoint diagnostic, after main run."""

import json
from pathlib import Path

import numpy as np  # type: ignore[import-not-found]

from playbook.experiments.calibration import metadata
from playbook.experiments.calibration_joint import evaluate, simulate, weights


def main() -> None:
    """Same outer datasets, independent deeper bootstrap streams; no scenario tuning."""
    root = Path("reports/m6-calibration-v2")
    results = []
    for track, file in [("A", "formal.json"), ("B", "delegation-formal.json")]:
        tasks = metadata(Path("datasets/m6") / file)
        cats = {t["category"] for t in tasks}
        pw = np.array(
            [1 / len(cats) / sum(x["category"] == t["category"] for x in tasks) for t in tasks]
        )
        k = 8 if track == "A" else 4
        for scenario in ("null", "partial", "boundary", "strong"):
            for i in range(100):
                seed = 20261210 + i + 100000 + (track == "B") * 1000000
                rng = np.random.default_rng(seed)
                a, t, truth, ratios = simulate(tasks, k, scenario, rng)
                w = weights(tasks, 50000, rng)
                ai, ti, dual, _ = evaluate(w, pw, a, t, k, [t["category"] for t in tasks])
                original = json.loads(
                    (root / f"{track}-{scenario}-copies1-d10000" / f"{i:05}.json").read_text()
                )
                results.append(
                    dict(
                        track=track,
                        scenario=scenario,
                        iteration=i,
                        accuracy_miss=bool(np.any((ai[0] > truth) | (ai[1] < truth))),
                        token_miss=bool(np.any((ti[0] > ratios) | (ti[1] < ratios))),
                        first_power=bool(dual[0]),
                        original_first_power=original["first_power"],
                        coverage=bool(
                            np.all(
                                (ai[0] <= truth)
                                & (ai[1] >= truth)
                                & (ti[0] <= ratios)
                                & (ti[1] >= ratios)
                            )
                        ),
                    )
                )
    (root / "tail-50000.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
