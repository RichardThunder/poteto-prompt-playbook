"""Versioned contrast graph and conservative bounded-family inference (offline only)."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np  # type: ignore[import-not-found]

from playbook.experiments.calibration import metadata, wilson
from playbook.experiments.calibration_joint import weights

SCHEMA = "m6-graph-hoeffding-1"


def graph(track: str) -> list[tuple[int, int]]:
    """Return (treatment, reference), in preregistered order."""
    if track not in {"A", "B"}:
        raise ValueError("Unknown track")
    return [(i, 0) for i in range(1, 9)] if track == "A" else [(1, 0), (2, 0), (3, 2), (4, 3)]


def point_weights(tasks: list[dict[str, str]]) -> Any:
    """Equal category weights, fixed before outcomes."""
    counts = Counter(t["category"] for t in tasks)
    return np.array([1 / len(counts) / counts[t["category"]] for t in tasks])


def intervals(
    tasks: list[dict[str, str]], accuracy: Any, usage: Any, track: str, cap: float
) -> tuple[Any, Any, Any]:
    """Hoeffding union bound over k paired differences and k+1 usage means.

    Independent families; arbitrary dependence inside a family, across categories,
    variants and repeats. Usage cap must be a design bound, never an observed maximum.
    Unknown observations block inference. No bootstrap approximation or fitted constants.
    """
    edges = graph(track)
    variants = max(x for edge in edges for x in edge) + 1
    if accuracy.shape != (len(tasks), variants) or usage.shape != accuracy.shape:
        raise ValueError("Incomplete paired matrix")
    if not np.isfinite(accuracy).all() or not np.isfinite(usage).all():
        raise ValueError("Unknown observations block inference")
    if cap <= 0 or np.any((accuracy < 0) | (accuracy > 1) | (usage < 0) | (usage > cap)):
        raise ValueError("Outside prespecified bounds")
    pw = point_weights(tasks)
    families = {f: i for i, f in enumerate(sorted({t["family"] for t in tasks}))}
    masses = np.bincount([families[t["family"]] for t in tasks], weights=pw)
    radius = np.sqrt(sum(m * m for m in masses) / 2 * np.log(2 * (len(edges) + variants) / 0.05))
    pa = np.array([pw @ (accuracy[:, a] - accuracy[:, b]) for a, b in edges])
    ai = np.array([np.maximum(-1, pa - 2 * radius), np.minimum(1, pa + 2 * radius)])
    means = pw @ usage
    lo, hi = np.maximum(0, means - cap * radius), np.minimum(cap, means + cap * radius)
    ti = np.array(
        [
            [lo[a] / hi[b] if hi[b] else 0 for a, b in edges],
            [hi[a] / lo[b] if lo[b] else np.inf for a, b in edges],
        ]
    )
    ratios = np.array([means[a] / means[b] if means[b] else np.inf for a, b in edges])
    return ai, ti, (ai[0] > 0) & (pa >= 0.05) & (ti[1] < 1) & (ratios <= 0.9)


def generate(
    tasks: list[dict[str, str]], track: str, scenario: str, baseline: float, rng: Any
) -> tuple[Any, Any, Any, Any]:
    """Conditional finite-task truth. B effects accumulate along the actual graph."""
    edges = graph(track)
    v = max(a for a, _ in edges) + 1
    fs = sorted({t["family"] for t in tasks})
    family_index = {f: i for i, f in enumerate(fs)}
    fi = np.array([family_index[t["family"]] for t in tasks])
    # All common category effects are fixed design effects; family slopes independent.
    cs = sorted({t["category"] for t in tasks})
    ci = np.array([cs.index(t["category"]) for t in tasks])
    latent = rng.uniform(-0.08, 0.08, len(fs))[fi] + np.linspace(-0.03, 0.03, len(cs))[ci]
    p = np.zeros((len(tasks), v))
    p[:, 0] = np.clip(baseline + latent, 0, 1)
    scale = np.ones(v)
    for j, (a, b) in enumerate(edges):
        active = scenario != "null" and (scenario != "partial" or j % 2 == 0)
        delta = (0.05 if scenario == "boundary" else 0.15) if active else 0
        slope = rng.uniform(-0.04, 0.04, len(fs))[fi] if active else 0
        p[:, a] = np.clip(p[:, b] + delta + slope, 0, 1)
        scale[a] = scale[b] * ((0.90 if scenario == "boundary" else 0.75) if active else 1)
    if baseline == 1:
        p[:] = 1  # genuine deterministic quality ceiling, including all treatments
    common = rng.random((len(tasks), 3, 1))
    u = np.where(rng.random((len(tasks), 3, v)) < 0.7, common, rng.random((len(tasks), 3, v)))
    accuracy = (u < p[:, None, :]).mean(axis=1)
    base = rng.integers(8000, 12001, (len(tasks), 3, 1))
    usage = (base * scale * rng.choice([0.8, 1.2], (len(tasks), 3, v))).mean(axis=1)
    pw = point_weights(tasks)
    truth = np.array([pw @ (p[:, a] - p[:, b]) for a, b in edges])
    return accuracy, usage, truth, np.array([scale[a] / scale[b] for a, b in edges])


def percentile(w: Any, accuracy: Any, usage: Any, track: str) -> tuple[Any, Any]:
    """Legacy percentile law, corrected contrast graph, unchanged tail indices."""
    edges = graph(track)
    a = w @ np.array([accuracy[:, a] - accuracy[:, b] for a, b in edges]).T
    a[np.abs(a) < 1e-14] = 0
    t = np.array([(w @ usage[:, a]) / (w @ usage[:, b]) for a, b in edges]).T
    tail = 0.05 / (4 * len(edges))
    ix = [int(tail * (len(w) - 1)), int((1 - tail) * (len(w) - 1))]
    return np.sort(a, axis=0)[ix], np.sort(t, axis=0)[ix]


def main() -> None:
    """Frozen independent acceptance grid; analytical method needs zero inner draws."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--n", type=int, default=2401)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    protocol: dict[str, Any] = dict(
        schema=SCHEMA,
        source=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        outer=args.n,
        acceptance_seed=910271,
        development_seed=72901,
        graphs={t: graph(t) for t in ("A", "B")},
        cap=20000,
        legacy=args.legacy,
        estimand="conditional finite-task expected weighted outcome",
        criteria=(
            "FWER Wilson upper <= .05; coverage Wilson lower >= .95; "
            "strong first power Wilson lower >= .80"
        ),
        copies=[1, 2, 4],
        baselines=[0.65, 0.85, 1],
        scenarios=["null", "partial", "boundary", "strong", "missing", "usage"],
    )
    path = args.output / "protocol.json"
    if path.exists() and json.loads(path.read_text()) != protocol:
        raise ValueError("Frozen protocol mismatch")
    path.write_text(json.dumps(protocol, indent=2) + "\n")
    for track in ("B",) if args.legacy else ("A", "B"):
        for copies in [1] if args.legacy else [1, 2, 4]:
            tasks = metadata(
                Path("datasets/m6") / ("formal.json" if track == "A" else "delegation-formal.json"),
                copies,
            )
            for baseline in [0.85] if args.legacy else [0.65, 0.85, 1]:
                for scenario in protocol["scenarios"]:
                    dest = args.output / f"{track}-{copies}-{baseline}-{scenario}.json"
                    if dest.exists():
                        continue
                    records = []
                    for i in range(args.n):
                        rng = np.random.default_rng(
                            910271 + i + copies * 100000 + (track == "B") * 1000000
                        )
                        a, t, truth, ratios = generate(tasks, track, scenario, baseline, rng)
                        blocked = scenario in {"missing", "usage"}
                        if blocked:
                            # Unknown sentinel: complete schedule must block both endpoints.
                            (a if scenario == "missing" else t)[0, -1] = np.nan
                            try:
                                intervals(tasks, a, t, track, 20000)
                            except ValueError:
                                records.append(dict(blocked=True))
                                continue
                            raise AssertionError("Unknown did not block")
                        if args.legacy:
                            ai, ti = percentile(weights(tasks, 10000, rng), a, t, track)
                            pw = point_weights(tasks)
                            dual = np.array(
                                [
                                    (ai[0, j] > 0)
                                    and (pw @ (a[:, x] - a[:, y]) >= 0.05)
                                    and (ti[1, j] < 1)
                                    and (pw @ t[:, x] / (pw @ t[:, y]) <= 0.9)
                                    for j, (x, y) in enumerate(graph(track))
                                ]
                            )
                        else:
                            ai, ti, dual = intervals(tasks, a, t, track, 20000)
                        amiss = (ai[0] > truth + 1e-12) | (ai[1] < truth - 1e-12)
                        tmiss = (ti[0] > ratios + 1e-12) | (ti[1] < ratios - 1e-12)
                        null_a, null_t = np.abs(truth) < 1e-12, np.abs(ratios - 1) < 1e-12
                        records.append(
                            dict(
                                blocked=False,
                                coverage=bool(not np.any(amiss | tmiss)),
                                fwer=bool(np.any(amiss & null_a) or np.any(tmiss & null_t))
                                if np.any(null_a | null_t)
                                else None,
                                power=bool(dual[0]),
                                false_claim=bool(np.any(dual & (null_a | null_t))),
                            )
                        )
                    summary = dict(
                        track=track,
                        copies=copies,
                        baseline=baseline,
                        scenario=scenario,
                        blocked=sum(r["blocked"] for r in records),
                    )
                    for key in ("coverage", "fwer", "power", "false_claim"):
                        vals = [r[key] for r in records if key in r and r[key] is not None]
                        summary[key] = dict(
                            hits=sum(vals), denominator=len(vals), mc95=wilson(sum(vals), len(vals))
                        )
                    dest.write_text(
                        json.dumps(dict(summary=summary, records=records), indent=2) + "\n"
                    )
                    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
