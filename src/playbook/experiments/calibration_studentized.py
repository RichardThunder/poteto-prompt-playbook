"""V4 offline paired-family t / Fieller investigation, without usage bounds."""

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np  # type: ignore[import-not-found]
from scipy.stats import t as student_t  # type: ignore[import-not-found]

from playbook.experiments.calibration import metadata, wilson
from playbook.experiments.calibration_graph import generate, graph, point_weights
from playbook.experiments.calibration_population import truth

SCHEMA = "m6-family-t-fieller-4"


def intervals(
    tasks: list[dict[str, str]], accuracy: Any, usage: Any, track: str
) -> tuple[Any, Any, Any]:
    """Independent family contributions; t approximation, Bonferroni across 2k endpoints.

    Raw contributions retain fixed category weights and cross-category dependence.
    Heterogeneous expected contributions add conservative variance, asymptotically.
    No finite-sample guarantee for nonnormal families is asserted.
    """
    edges = graph(track)
    v = max(a for a, _ in edges) + 1
    if accuracy.shape != (len(tasks), v) or usage.shape != accuracy.shape:
        raise ValueError("Incomplete paired matrix")
    if not np.isfinite(accuracy).all() or not np.isfinite(usage).all():
        raise ValueError("Unknown observations block inference")
    if np.any((accuracy < 0) | (accuracy > 1)) or np.any(usage < 0):
        raise ValueError("Invalid observations")
    fs = sorted({t["family"] for t in tasks})
    n = len(fs)
    if n < 3:
        raise ValueError("Insufficient independent families")
    fi = np.array([fs.index(t["family"]) for t in tasks])
    pw = point_weights(tasks)

    # n times weighted family sums: their mean is exactly the target point estimate.
    def contributions(matrix: Any) -> Any:
        out = np.zeros((n, v))
        np.add.at(out, fi, matrix * pw[:, None] * n)
        return out

    ac, tc = contributions(accuracy), contributions(usage)
    critical = float(student_t.ppf(1 - 0.05 / (4 * len(edges)), n - 1))
    ai, ti, dual = [], [], []
    for a, b in edges:
        d = ac[:, a] - ac[:, b]
        delta = float(d.mean())
        se = float(d.std(ddof=1) / np.sqrt(n))
        # A degenerate empirical distribution supplies no generalization evidence.
        al, ah = (-1.0, 1.0) if se <= 1e-14 else (delta - critical * se, delta + critical * se)
        x, y = tc[:, b], tc[:, a]
        mx, my = float(x.mean()), float(y.mean())
        cov = np.cov(np.array([x, y]), ddof=1) / n
        vx, vy, cxy = float(cov[0, 0]), float(cov[1, 1]), float(cov[0, 1])
        q = critical**2
        aa, bb, cc = mx**2 - q * vx, -2 * (mx * my - q * cxy), my**2 - q * vy
        disc = bb**2 - 4 * aa * cc
        # Unbounded/disconnected Fieller sets are conservatively enveloped.
        lo, hi = 0.0, float("inf")
        if aa > 0 and disc > 0 and vx + vy > 1e-14:
            lo, hi = max(0.0, (-bb - np.sqrt(disc)) / (2 * aa)), (-bb + np.sqrt(disc)) / (2 * aa)
        # Explicit paired mean difference test on the resource endpoint.
        td = y - x
        tse = float(td.std(ddof=1) / np.sqrt(n))
        saving = tse > 1e-14 and td.mean() + critical * tse < 0
        ratio = my / mx if mx > 0 else float("inf")
        ai.append([al, ah])
        ti.append([lo, hi])
        dual.append(al > 0 and delta >= 0.05 and hi < 1 and ratio <= 0.90 and saving)
    return np.array(ai).T, np.array(ti).T, np.array(dual)


def simulate(
    tasks: list[dict[str, str]], track: str, scenario: str, baseline: float, rng: Any, heavy: bool
) -> tuple[Any, Any, Any]:
    """Fresh family effects, heterogeneous slopes; optional finite-variance Pareto(3)."""
    a, u, _, ratios = generate(tasks, track, scenario, baseline, rng)
    if heavy:
        fs = sorted({t["family"] for t in tasks})
        fi = np.array([fs.index(t["family"]) for t in tasks])
        # Independent variant shocks plus common family scale; E multiplier = 1.
        common = (rng.pareto(3, len(fs)) + 1) * (2 / 3)
        shocks = (rng.pareto(3, (len(fs), u.shape[1])) + 1) * (2 / 3)
        u *= (common[:, None] * shocks)[fi]
    return a, u, ratios


def main() -> None:
    """Small development screen or independently seeded frozen acceptance grid."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--development", action="store_true")
    p.add_argument("--n", type=int, default=2401)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    seed = 472901 if args.development else 4910271
    protocol: dict[str, Any] = dict(
        schema=SCHEMA,
        source=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        seed=seed,
        outer=args.n,
        inner=0,
        copies=[1, 2, 4],
        baselines=[0.65, 0.85, 1],
        scenarios=["null", "partial", "boundary", "strong"],
        heavy=[False, True],
        method="paired raw family contributions; t(G-1); Fieller; Bonferroni 2k",
    )
    path = args.output / "protocol.json"
    if path.exists() and json.loads(path.read_text()) != protocol:
        raise ValueError("Frozen protocol mismatch")
    path.write_text(json.dumps(protocol, indent=2) + "\n")
    for track in ("A", "B"):
        for copies in protocol["copies"]:
            tasks = metadata(
                Path("datasets/m6") / ("formal.json" if track == "A" else "delegation-formal.json"),
                copies,
            )
            for baseline in protocol["baselines"]:
                for heavy in protocol["heavy"]:
                    for scenario in protocol["scenarios"]:
                        dest = args.output / f"{track}-{copies}-{baseline}-{heavy}-{scenario}.json"
                        if dest.exists():
                            continue
                        target = truth(
                            track, scenario, baseline, len({t["category"] for t in tasks})
                        )
                        records = []
                        ratios = np.ones(len(graph(track)))
                        for i in range(args.n):
                            rng = np.random.default_rng(
                                seed + i + copies * 100000 + (track == "B") * 1000000
                            )
                            a, u, ratios = simulate(tasks, track, scenario, baseline, rng, heavy)
                            ai, ti, dual = intervals(tasks, a, u, track)
                            am = (ai[0] > target + 1e-12) | (ai[1] < target - 1e-12)
                            tm = (ti[0] > ratios + 1e-12) | (ti[1] < ratios - 1e-12)
                            na, nt = np.abs(target) < 1e-12, np.abs(ratios - 1) < 1e-12
                            records.append(
                                dict(
                                    coverage=bool(not np.any(am | tm)),
                                    fwer=bool(np.any(am & na) or np.any(tm & nt))
                                    if np.any(na | nt)
                                    else None,
                                    power=dual.tolist(),
                                )
                            )
                        summary: dict[str, Any] = {}
                        for key in ("coverage", "fwer"):
                            vals = [r[key] for r in records if r[key] is not None]
                            summary[key] = dict(
                                hits=sum(vals),
                                denominator=len(vals),
                                mc95=wilson(sum(vals), len(vals)),
                            )
                        summary["power"] = [
                            dict(
                                hits=sum(r["power"][j] for r in records),
                                denominator=args.n,
                                mc95=wilson(sum(r["power"][j] for r in records), args.n),
                            )
                            for j in range(len(graph(track)))
                        ]
                        dest.write_text(
                            json.dumps(
                                dict(
                                    truth=target.tolist(),
                                    ratios=ratios.tolist(),
                                    families=len({t["family"] for t in tasks}),
                                    summary=summary,
                                    records=records,
                                )
                            )
                            + "\n"
                        )


if __name__ == "__main__":
    main()
