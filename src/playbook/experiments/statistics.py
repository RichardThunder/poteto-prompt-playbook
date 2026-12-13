"""Paired family bootstrap with explicit disjoint and global sampling versions."""

import random
from collections import defaultdict
from statistics import mean

from playbook.experiments.core import Receipt


def _crosses(population: dict[str, list[str]]) -> bool:
    return len({f for fs in population.values() for f in fs}) != sum(map(len, population.values()))


def _resamples(
    population: dict[str, list[str]], draws: int, rng: random.Random
) -> tuple[list[dict[str, list[str]]], int]:
    """Synchronous global family draws conditional on complete category coverage."""
    if draws < 100:
        raise ValueError("At least 100 draws required")
    if not _crosses(population):
        return [
            {c: rng.choices(fs, k=len(fs)) for c, fs in population.items()} for _ in range(draws)
        ], 0
    families = sorted({f for fs in population.values() for f in fs})
    membership = {c: set(fs) for c, fs in population.items()}
    samples = []
    rejected = 0
    for _ in range(draws * 100):
        chosen = rng.choices(families, k=len(families))
        sample = {c: [f for f in chosen if f in fs] for c, fs in membership.items()}
        if all(sample.values()):
            samples.append(sample)
            if len(samples) == draws:
                return samples, rejected
        else:
            rejected += 1
    raise ValueError("Insufficient complete-category bootstrap draws; inference unavailable")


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
    if any(r.status == "not_run" for r in selected):
        raise ValueError("Incomplete paired receipts")
    if len({(r.task, r.family, r.category) for r in selected}) != len(tasks):
        raise ValueError("Task metadata differs across repeats")
    categories = {p["B"].task: p["B"].category for p in pairs.values()}
    known = all(r.tokens is not None for r in selected)

    def estimate(sample: dict[str, list[str]]) -> tuple[float, float | None]:
        accuracy, base_tokens, new_tokens = [], [], []
        for category, fs in sample.items():
            ids = [t for f in fs for t in families[f] if categories[t] == category]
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
    resamples, rejected = _resamples(population, draws, rng)
    samples = [estimate(sample) for sample in resamples]
    # Eight comparisons, two endpoints, two tails.
    tail = 0.05 / (2 * 8) / 2

    def interval(index: int) -> list[float] | None:
        values = sorted(value for s in samples if (value := s[index]) is not None)
        if len(values) != draws:
            return None
        return [values[int(tail * (draws - 1))], values[int((1 - tail) * (draws - 1))]]

    acc, tokens = interval(0), interval(1)
    degenerate = any(len(fs) < 2 for fs in population.values())
    dual = bool(
        not degenerate
        and acc
        and tokens
        and acc[0] > 0
        and point[0] >= 0.05
        and tokens[1] < 1
        and point[1] is not None
        and point[1] <= 0.90
    )
    return {
        "schema_version": "m6-analysis-3" if _crosses(population) else "m6-analysis-2",
        "sampling_method": "global_family_conditional"
        if _crosses(population)
        else "category_stratified_family",
        "rejected_draws": rejected,
        "effective_draws": draws,
        "accuracy_delta": point[0],
        "token_ratio": point[1],
        "accuracy_interval": acc,
        "token_interval": tokens,
        "dual_benefit": dual,
        "noninferior_savings": bool(
            not degenerate
            and acc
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
        "degenerate": degenerate,
        "inference_blocked_reason": "Too few families in a category" if degenerate else None,
        "draws": draws,
        "seed": seed,
        "comparisons": 8,
    }


def report(plan: dict, rows: list[Receipt], *, draws: int = 10000) -> dict:
    """Account for every planned slot; paired inference requires complete blocks."""
    lookup = {r.trial: r for r in rows}
    if len(lookup) != len(rows):
        raise ValueError("Duplicate receipts")
    slots = {s["trial"]: s for s in plan["schedule"]}
    for row in rows:
        if row.trial not in slots or any(
            getattr(row, k) != slots[row.trial][k] for k in ("task", "variant", "repeat")
        ):
            raise ValueError("Receipt does not match frozen slot")
    tasks = {t["id"]: t for t in plan["tasks"]}
    for row in rows:
        task = tasks[row.task]
        if (row.family, row.category) != (task["family"], task["category"]):
            raise ValueError("Receipt metadata differs from frozen task")
    all_rows = []
    for slot in plan["schedule"]:
        task = tasks[slot["task"]]
        all_rows.append(
            lookup.get(slot["trial"])
            or Receipt(**slot, family=task["family"], category=task["category"], status="not_run")
        )
    complete = all(r.status != "not_run" for r in all_rows)
    comparisons = {}
    bounds = {}
    for variant in plan["prompts"]:
        if variant == "B":
            continue
        selected = [r for r in all_rows if r.variant in {"B", variant}]
        unknown = {"not_run", "transport_error", "approval_denied", "interrupted"}
        # Category equal weighting, task/repeat balanced by the frozen schedule.
        lows, highs = [], []
        for category in sorted({r.category for r in selected}):
            group = [r for r in selected if r.category == category]
            n = sum(r.variant == "B" for r in group)
            base = sum(r.variant == "B" and r.status == "success" for r in group)
            new = sum(r.variant == variant and r.status == "success" for r in group)
            bm = sum(r.variant == "B" and r.status in unknown for r in group)
            vm = sum(r.variant == variant and r.status in unknown for r in group)
            lows.append((new - base - bm) / n)
            highs.append((new + vm - base) / n)
        bounds[variant] = [mean(lows), mean(highs)]
        if complete:
            comparisons[variant] = compare(all_rows, variant, draws=draws)
    return {
        "schema_version": "m6-report-3",
        "planned": len(all_rows),
        "observed": len(rows),
        "complete_blocks_required": True,
        "comparisons": comparisons,
        "factorial": factorial(all_rows, draws=draws) if complete else {"available": False},
        "power": {v: power_simulation(all_rows, v) for v in plan["prompts"] if v != "B"}
        if complete
        else {},
        "sensitivity": sensitivity(all_rows, draws=draws) if complete else {},
        "missing_accuracy_bounds": bounds,
        "unknown_usage": sum(r.tokens is None for r in all_rows),
        "statuses": {
            s: sum(r.status == s for r in all_rows) for s in sorted({r.status for r in all_rows})
        },
        "interpretation": "Development data are exploratory; formal 120-task set remains required.",
    }


def factorial(rows: list[Receipt], *, draws: int = 10000, seed: int = 6) -> dict:
    """Exploratory factorial contrasts; shared families are sampled synchronously."""
    variants = {"B", "T", "S", "V", "TS", "TV", "SV", "TSV"}
    blocks: dict[tuple[str, int], dict[str, Receipt]] = defaultdict(dict)
    for row in rows:
        if row.variant in variants:
            if row.variant in blocks[row.task, row.repeat]:
                raise ValueError("Duplicate factorial slot")
            blocks[row.task, row.repeat][row.variant] = row
    if not blocks or any(set(b) != variants for b in blocks.values()):
        return {"available": False, "reason": "Incomplete factorial blocks"}
    strata: dict[str, dict[str, list[dict[str, Receipt]]]] = defaultdict(lambda: defaultdict(list))
    for block in blocks.values():
        b = block["B"]
        if any((r.family, r.category) != (b.family, b.category) for r in block.values()):
            raise ValueError("Factorial metadata differs")
        strata[b.category][b.family].append(block)
    rng = random.Random(seed)
    population = {c: sorted(fs) for c, fs in strata.items()}
    resamples, rejected = _resamples(population, draws, rng)
    results = {}
    for factors in ("T", "S", "V", "TS", "TV", "SV", "TSV"):

        def estimate(sample: dict[str, list[str]], factors: str = factors) -> float:
            return mean(
                mean(
                    mean(
                        sum(
                            (1 if sum(f in v for f in factors) % 2 == len(factors) % 2 else -1)
                            * float(block[v].status == "success")
                            for v in variants
                        )
                        / 4
                        for block in strata[c][f]
                    )
                    for f in families
                )
                for c, families in sample.items()
            )

        samples = sorted(estimate(sample) for sample in resamples)
        results[factors] = {
            "effect": estimate(population),
            "exploratory_interval": [
                samples[int(0.025 * (draws - 1))],
                samples[int(0.975 * (draws - 1))],
            ],
        }
    return {
        "available": True,
        "contrasts": results,
        "confirmatory": False,
        "schema_version": "m6-factorial-3" if _crosses(population) else "m6-factorial-2",
        "rejected_draws": rejected,
        "effective_draws": draws,
    }


def power_simulation(
    rows: list[Receipt], variant: str, *, simulations: int = 1000, seed: int = 6
) -> dict:
    """Exploratory paired-cluster Monte Carlo, preserving resource/quality covariance."""
    from math import log, sqrt
    from statistics import NormalDist, stdev

    paired: dict[tuple[str, int], dict[str, Receipt]] = defaultdict(dict)
    for row in rows:
        if row.variant in {"B", variant}:
            paired[row.task, row.repeat][row.variant] = row
    if not paired or any(set(b) != {"B", variant} for b in paired.values()):
        return {"available": False, "reason": "Incomplete pairs"}
    clusters: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for block in paired.values():
        base, new = block["B"], block[variant]
        if base.tokens is None or new.tokens is None or base.tokens <= 0 or new.tokens <= 0:
            return {"available": False, "reason": "Unknown or zero usage"}
        clusters[base.family].append(
            (
                float(new.status == "success") - float(base.status == "success"),
                log(new.tokens / base.tokens),
            )
        )
    vectors = [(mean(a for a, _ in vs), mean(t for _, t in vs)) for vs in clusters.values()]
    if len(vectors) < 2:
        return {"available": False, "reason": "Too few independent families"}
    center_a, center_t = mean(a for a, _ in vectors), mean(t for _, t in vectors)
    sd_a, sd_t = stdev(a for a, _ in vectors), stdev(t for _, t in vectors)
    if sd_a == 0 or sd_t == 0:
        return {
            "available": False,
            "reason": "Degenerate development variance; cannot establish power",
        }
    rng = random.Random(seed)
    z = NormalDist().inv_cdf(1 - 0.05 / 32)
    estimates = {}
    for n in sorted({len(vectors), 120, 240, 480}):
        detected, full = 0, 0
        for _ in range(simulations):
            sample = rng.choices(vectors, k=n)
            accuracy = 0.05 + mean(a for a, _ in sample) - center_a
            tokens = log(0.90) + mean(t for _, t in sample) - center_t
            significant = accuracy - z * sd_a / sqrt(n) > 0 and tokens + z * sd_t / sqrt(n) < 0
            detected += significant
            full += significant and accuracy >= 0.05 and tokens <= log(0.90)
        estimates[str(n)] = {
            "joint_detection_power": detected / simulations,
            "full_practical_rule_power": full / simulations,
        }
    return {
        "available": True,
        "method": "normal_interval_planning_approximation",
        "bootstrap_decision_power_validated": False,
        "sample_size_unit": "independent_families_not_tasks",
        "estimates": estimates,
        "simulations": simulations,
        "target_accuracy": 0.05,
        "target_token_ratio": 0.90,
        "seed": seed,
        "adequacy_established": False,
        "limitation": "Exploratory normal-interval planning approximation; pooled family noise. "
        "Validate category-stratified bootstrap power before formal freeze.",
    }


def sensitivity(rows: list[Receipt], *, draws: int = 10000) -> dict:
    """Exclude infrastructure faults only in secondary complete-pair analysis."""
    faults = {"transport_error", "approval_denied", "rate_limited", "interrupted", "not_run"}
    results = {}
    for variant in sorted({r.variant for r in rows} - {"B"}):
        pairs: dict[tuple[str, int], list[Receipt]] = defaultdict(list)
        for row in rows:
            if row.variant in {"B", variant}:
                pairs[row.task, row.repeat].append(row)
        retained = [
            r
            for pair in pairs.values()
            if len(pair) == 2 and all(r.status not in faults for r in pair)
            for r in pair
        ]
        results[variant] = {
            "retained": len(retained),
            "excluded": sum(map(len, pairs.values())) - len(retained),
            "comparison": compare(retained, variant, draws=draws) if retained else None,
        }
    return results
