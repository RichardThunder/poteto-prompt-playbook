"""Independent-family population validation with exact integrated clipped truth."""

import hashlib
import itertools
import json
import math
from pathlib import Path
from typing import Any

import numpy as np  # type: ignore[import-not-found]

from playbook.experiments.calibration import metadata, wilson
from playbook.experiments.calibration_graph import generate, graph, intervals


def clipped_mean(location: float, widths: list[float]) -> float:
    """E[min(1, location + sum Uniform(0,width))], nonnegative inputs.

    Integrate the positive part by inclusion/exclusion over a rectangular box.
    This oracle integrates the generator; it never estimates truth from outcomes.
    """
    n = len(widths)
    excess = sum(
        (-1) ** sum(bits)
        * max(location + sum(widths) - 1 - sum(w * b for w, b in zip(widths, bits, strict=True)), 0)
        ** (n + 1)
        for bits in itertools.product((0, 1), repeat=n)
    ) / (math.factorial(n + 1) * math.prod(widths))
    return location + sum(widths) / 2 - excess


def truth(track: str, scenario: str, baseline: float, categories: int) -> Any:
    """Fixed category allocation, fresh independent families and family slopes."""
    edges = graph(track)
    paths: dict[int, int] = {0: 0}
    for j, (a, b) in enumerate(edges):
        paths[a] = paths[b] + int(scenario != "null" and (scenario != "partial" or j % 2 == 0))
    values = []
    for variant in range(len(edges) + 1):
        steps = paths[variant]
        delta = 0.05 if scenario == "boundary" else 0.15
        values.append(
            np.mean(
                [
                    clipped_mean(
                        baseline + c - 0.08 + steps * (delta - 0.04), [0.16] + [0.08] * steps
                    )
                    for c in np.linspace(-0.03, 0.03, categories)
                ]
            )
        )
    return (
        np.zeros(len(edges))
        if baseline == 1
        else np.array([values[a] - values[b] for a, b in edges])
    )


def main() -> None:
    """Independent acceptance seeds, 2401 outer trials per population cell."""
    out = Path("reports/m6-calibration-v3-population")
    out.mkdir(parents=True, exist_ok=True)
    protocol = dict(
        source=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        method_source=hashlib.sha256(
            Path(__file__).with_name("calibration_graph.py").read_bytes()
        ).hexdigest(),
        estimand="category-equal population mean at fixed category allocation",
        seed=1910271,
        outer=2401,
        cap=20000,
        oracle="exact rectangular integration of clipped additive uniform slopes",
    )
    path = out / "protocol.json"
    if path.exists() and json.loads(path.read_text()) != protocol:
        raise ValueError("Frozen population protocol mismatch")
    path.write_text(json.dumps(protocol, indent=2) + "\n")
    for track in ("A", "B"):
        for copies in (1, 2, 4):
            tasks = metadata(
                Path("datasets/m6") / ("formal.json" if track == "A" else "delegation-formal.json"),
                copies,
            )
            for baseline in (0.65, 0.85, 1):
                for scenario in ("null", "partial", "boundary", "strong"):
                    path = out / f"{track}-{copies}-{baseline}-{scenario}.json"
                    if path.exists():
                        continue
                    target = truth(track, scenario, baseline, len({t["category"] for t in tasks}))
                    records = []
                    for i in range(2401):
                        a, t, _, ratios = generate(
                            tasks,
                            track,
                            scenario,
                            baseline,
                            np.random.default_rng(
                                1910271 + i + copies * 100000 + (track == "B") * 1000000
                            ),
                        )
                        ai, ti, dual = intervals(tasks, a, t, track, 20000)
                        amiss = (ai[0] > target + 1e-12) | (ai[1] < target - 1e-12)
                        tmiss = (ti[0] > ratios + 1e-12) | (ti[1] < ratios - 1e-12)
                        na, nt = np.abs(target) < 1e-12, np.abs(ratios - 1) < 1e-12
                        records.append(
                            dict(
                                coverage=bool(not np.any(amiss | tmiss)),
                                fwer=bool(np.any(amiss & na) or np.any(tmiss & nt))
                                if np.any(na | nt)
                                else None,
                                power=bool(dual[0]),
                            )
                        )
                    summary = {}
                    for key in ("coverage", "fwer", "power"):
                        vals = [r[key] for r in records if r[key] is not None]
                        summary[key] = dict(
                            hits=sum(vals), denominator=len(vals), mc95=wilson(sum(vals), len(vals))
                        )
                    path.write_text(
                        json.dumps(
                            dict(truth=target.tolist(), summary=summary, records=records), indent=2
                        )
                        + "\n"
                    )


if __name__ == "__main__":
    main()
