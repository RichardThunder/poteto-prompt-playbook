"""Offline scenario calibration through the frozen comparison implementations.

No development outcomes are used to fit these deliberately hypothetical mechanisms.
"""

import argparse
import json
import math
import random
from collections import Counter
from pathlib import Path

from playbook.experiments import b_compare, statistics
from playbook.experiments.core import Receipt, digest

SCENARIOS = {
    "null": (0.0, 1.0),
    "tokens_only": (0.0, 0.85),
    "accuracy_only": (0.08, 1.0),
    "target": (0.05, 0.90),
    "strong": (0.15, 0.75),
}


def wilson(hits: int, total: int) -> list[float]:
    """95% binomial Monte Carlo interval, including zero observed events."""
    if not total:
        return [0.0, 1.0]
    z = 1.959963984540054
    p = hits / total
    d = 1 + z * z / total
    center = (p + z * z / (2 * total)) / d
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total**2)) / d
    return [max(0, center - radius), min(1, center + radius)]


def metadata(path: Path, copies: int = 1) -> list[dict[str, str]]:
    """Replicate full family/category incidence, adding independent hypothetical families."""
    source = json.loads(path.read_text())
    return [
        dict(
            id=f"{t['id']}:{i}",
            family=f"{t['family']}:{i}",
            category=t.get("metadata", {}).get("split", t["category"]),
        )
        for i in range(copies)
        for t in source
    ]


def generate(
    tasks: list[dict[str, str]],
    *,
    scenario: str,
    baseline: float,
    seed: int,
    missing: str = "none",
    repeats: int = 3,
) -> list[Receipt]:
    """Paired Bernoulli outcomes with family, category, task and repeat variation.

    Shared uniform creates positive pairing; independent innovations prevent zero
    paired noise under the null. Quality and resource share the family effect.
    """
    rng = random.Random(seed)
    delta, ratio = SCENARIOS[scenario]
    family = {f: rng.uniform(-0.08, 0.08) for f in sorted({t["family"] for t in tasks})}
    category = {c: rng.uniform(-0.03, 0.03) for c in sorted({t["category"] for t in tasks})}
    rows = []
    for t in tasks:
        latent = family[t["family"]] + category[t["category"]] + rng.uniform(-0.02, 0.02)
        p = min(1, max(0, baseline + latent))
        q = min(1, max(0, baseline + latent + delta))
        for repeat in range(repeats):
            shared = rng.random()
            for variant, probability, scale in (("B", p, 1.0), ("X", q, ratio)):
                u = shared if rng.random() < 0.7 else rng.random()
                tokens = round(10000 * math.exp(2 * latent + rng.gauss(0, 0.15)) * scale)
                status = "success" if u < probability else "task_failure"
                unknown = missing == "usage" and rng.random() < 0.01
                if missing == "receipt" and rng.random() < 0.01:
                    continue
                rows.append(
                    Receipt(
                        trial=f"{t['id']}:{repeat}:{variant}",
                        task=t["id"],
                        family=t["family"],
                        category=t["category"],
                        variant=variant,
                        repeat=repeat,
                        status=status,
                        input_tokens=None if unknown else tokens,
                        output_tokens=0,
                        offline=True,
                    )
                )
    return rows


def run(
    path: Path,
    *,
    track: str,
    simulations: int,
    draws: int,
    seed: int,
    copies: int = 1,
    baselines: tuple[float, ...] = (0.65, 0.85, 1.0),
    missing_modes: tuple[str, ...] = ("none", "usage", "receipt"),
) -> dict:
    """Apply actual complete comparison decisions to every simulated dataset."""
    if simulations < 1 or draws < 100 or copies < 1:
        raise ValueError("Require simulations>=1, draws>=100, copies>=1")
    tasks = metadata(path, copies)
    compare = statistics.compare if track == "A" else b_compare.compare
    records = []
    for baseline in baselines:
        for scenario in SCENARIOS:
            for missing in missing_modes:
                counts: Counter[str] = Counter()
                effective = rejected = 0
                for iteration in range(simulations):
                    # Common random numbers across scenarios; no scenario selection by results.
                    rows = generate(
                        tasks,
                        scenario=scenario,
                        baseline=baseline,
                        seed=seed + iteration,
                        missing=missing,
                    )
                    try:
                        if len(rows) != len(tasks) * 3 * 2:
                            raise ValueError("Incomplete frozen simulation schedule")
                        result = compare(rows, "X", draws=draws, seed=seed + iteration + 100000)
                    except ValueError:
                        counts["blocked"] += 1
                        continue
                    counts["completed"] += 1
                    for key in ("dual_benefit", "noninferior_savings"):
                        counts[key] += bool(result[key])
                    counts["unknown_usage"] += result["unknown_usage"] > 0
                    # Null endpoint coverage is exact despite clipping at the ceiling.
                    if scenario in ("null", "tokens_only"):
                        lo, hi = result["accuracy_interval"]
                        counts["accuracy_null_excluded"] += not lo <= 0 <= hi
                    if scenario in ("null", "accuracy_only") and result["token_interval"]:
                        lo, hi = result["token_interval"]
                        counts["token_null_excluded"] += not lo <= 1 <= hi
                    effective += result.get("effective_draws", draws)
                    rejected += result.get("rejected_draws", 0)
                records.append(
                    dict(
                        baseline=baseline,
                        scenario=scenario,
                        missing=missing,
                        counts=dict(counts),
                        rates={
                            k: dict(
                                estimate=counts[k] / simulations,
                                mc95=wilson(counts[k], simulations),
                            )
                            for k in (
                                "dual_benefit",
                                "noninferior_savings",
                                "blocked",
                                "accuracy_null_excluded",
                                "token_null_excluded",
                            )
                        },
                        effective_draws=effective,
                        rejected_draws=rejected,
                    )
                )
    return dict(
        schema_version="m6-calibration-1",
        track=track,
        metadata_sha256=digest(tasks),
        tasks=len(tasks),
        families=len({t["family"] for t in tasks}),
        category_families={
            c: len({t["family"] for t in tasks if t["category"] == c})
            for c in sorted({t["category"] for t in tasks})
        },
        simulations_per_cell=simulations,
        draws=draws,
        seed=seed,
        copies=copies,
        max_mc95_half_width=0.98 / math.sqrt(simulations),
        bootstrap_tail_expected_draws=draws * 0.05 / (4 * (8 if track == "A" else 4)),
        precision_adequate=simulations >= 2401 and draws >= 10000,
        adequacy_established=False,
        records=records,
        limitations=[
            "Hypothetical noise, not fitted from full-score or two-task development.",
            "Per-comparison errors only; union bound across K comparisons, not measured FWER.",
            "Copies add independent families with the same incidence; require new authored tasks.",
            "At exact practical thresholds full-rule power need not approach 80% as n grows.",
            "Coverage calibrated only for exact null endpoints; alternative coverage unvalidated.",
            "Nominal baseline 1.0 includes negative latent deviations; gains clip.",
            "Unknown usage blocks resource claims; missing receipt blocks complete pairing.",
        ],
    )


def main() -> None:
    """Write reproducible scenario results; explicit precision never implies release."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--track", choices=["A", "B"], required=True)
    parser.add_argument("--simulations", type=int, default=100)
    parser.add_argument("--draws", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(
        args.dataset,
        track=args.track,
        simulations=args.simulations,
        draws=args.draws,
        seed=args.seed,
        copies=args.copies,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
