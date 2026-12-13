"""Category-stratified paired family bootstrap, M6 B schema 1."""

import random
from collections import defaultdict
from statistics import mean

from playbook.experiments.core import Receipt


def compare(rows: list[Receipt], variant: str, *, draws: int = 10000, seed: int = 6) -> dict:
    """All attempts count; incomplete pairing is an error, unknown usage blocks savings."""
    if draws < 100:
        raise ValueError("At least 100 draws required")
    selected = [r for r in rows if r.variant in ("B", variant)]
    pairs: dict[tuple[str, int], dict[str, Receipt]] = defaultdict(dict)
    for row in selected:
        key = (row.task, row.repeat)
        if row.variant in pairs[key]:
            raise ValueError("Duplicate trial")
        pairs[key][row.variant] = row
    if not pairs or any(set(p) != {"B", variant} for p in pairs.values()):
        raise ValueError("Incomplete paired receipts")
    tasks: dict[str, list[dict[str, Receipt]]] = defaultdict(list)
    strata: dict[str, set[str]] = defaultdict(set)
    families: dict[str, list[str]] = defaultdict(list)
    for pair in pairs.values():
        b, v = pair["B"], pair[variant]
        if (b.family, b.category) != (v.family, v.category):
            raise ValueError("Pair metadata differs")
        tasks[b.task].append(pair)
        strata[b.category].add(b.family)
        if b.task not in families[b.family]:
            families[b.family].append(b.task)
    if len({f for fs in strata.values() for f in fs}) != sum(map(len, strata.values())):
        raise ValueError("A family cannot cross strata")
    known = all(r.tokens is not None for r in selected)

    def estimate(sample: dict[str, list[str]]) -> tuple[float, float | None]:
        accuracy, base_tokens, new_tokens = [], [], []
        for fs in sample.values():
            ids = [t for f in fs for t in families[f]]
            accuracy.append(
                mean(
                    mean(
                        float(p[variant].status == "success") - float(p["B"].status == "success")
                        for p in tasks[t]
                    )
                    for t in ids
                )
            )
            if known:
                base_tokens.append(mean(mean(p["B"].tokens or 0 for p in tasks[t]) for t in ids))
                new_tokens.append(mean(mean(p[variant].tokens or 0 for p in tasks[t]) for t in ids))
        denominator = mean(base_tokens) if known else 0
        return mean(accuracy), mean(new_tokens) / denominator if denominator else None

    population = {c: sorted(fs) for c, fs in strata.items()}
    point = estimate(population)
    rng = random.Random(seed)
    samples = [
        estimate({c: rng.choices(fs, k=len(fs)) for c, fs in population.items()})
        for _ in range(draws)
    ]
    # Four comparisons, two endpoints, two tails.
    tail = 0.05 / (2 * 4) / 2

    def interval(index: int) -> list[float] | None:
        values = sorted(value for s in samples if (value := s[index]) is not None)
        if len(values) != draws:
            return None
        return [values[int(tail * (draws - 1))], values[int((1 - tail) * (draws - 1))]]

    acc, tokens = interval(0), interval(1)
    dual = bool(
        acc
        and tokens
        and acc[0] > 0
        and point[0] >= 0.05
        and tokens[1] < 1
        and point[1] is not None
        and point[1] <= 0.90
    )
    return {
        "schema_version": "m6-analysis-2",
        "accuracy_delta": point[0],
        "token_ratio": point[1],
        "accuracy_interval": acc,
        "token_interval": tokens,
        "dual_benefit": dual,
        "noninferior_savings": bool(
            acc
            and tokens
            and acc[0] > -0.02
            and tokens[1] < 1
            and point[1] is not None
            and point[1] <= 0.9
        ),
        "attempts": len(selected),
        "unknown_usage": sum(r.tokens is None for r in selected),
        "failures": {
            s: sum(r.status == s for r in selected) for s in sorted({r.status for r in selected})
        },
        "degenerate": any(len(fs) < 2 for fs in population.values()),
        "draws": draws,
        "seed": seed,
        "comparisons": 4,
    }
