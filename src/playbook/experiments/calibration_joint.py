"""Offline joint calibration. Run with uv run --with numpy python -m ... ."""

import argparse
import hashlib
import json
import os
import random
import time
from pathlib import Path
from statistics import mean
from typing import Any

import numpy as np  # type: ignore[import-not-found]

from playbook.experiments import statistics
from playbook.experiments.calibration import metadata, wilson
from playbook.experiments.core import digest


def weights(tasks: list[dict[str, str]], draws: int, rng: Any) -> Any:
    """Same conditional family multinomial law as frozen compare, task-normalized."""
    families = sorted({t["family"] for t in tasks})
    cats = sorted({t["category"] for t in tasks})
    incidence = np.array([[t["family"] == f for t in tasks] for f in families], dtype=float)
    masks = [np.array([t["category"] == c for t in tasks]) for c in cats]
    cross = any(len({t["category"] for t in tasks if t["family"] == f}) > 1 for f in families)
    accepted = []
    remaining = draws
    while remaining:
        if cross:
            counts = rng.multinomial(
                len(families), np.ones(len(families)) / len(families), remaining
            )
        else:
            counts = np.zeros((remaining, len(families)))
            for mask in masks:
                ids = np.where(incidence[:, mask].sum(axis=1) > 0)[0]
                counts[:, ids] = rng.multinomial(len(ids), np.ones(len(ids)) / len(ids), remaining)
        raw = counts @ incidence
        good = np.logical_and.reduce([raw[:, mask].sum(axis=1) > 0 for mask in masks])
        raw = raw[good]
        w = np.zeros_like(raw)
        for mask in masks:
            w[:, mask] = raw[:, mask] / raw[:, mask].sum(axis=1)[:, None] / len(masks)
        accepted.append(w)
        remaining -= len(w)
    return np.concatenate(accepted)


def fixed_weights(tasks: list[dict[str, str]], draws: int, seed: int) -> Any:
    """Exact Python random sample stream for equivalence checks against compare."""
    pop = {
        c: sorted({t["family"] for t in tasks if t["category"] == c})
        for c in sorted({t["category"] for t in tasks})
    }
    samples, _ = statistics._resamples(pop, draws, random.Random(seed))
    result = np.zeros((draws, len(tasks)))
    for i, sample in enumerate(samples):
        for c, fs in sample.items():
            counts = np.array([fs.count(t["family"]) if t["category"] == c else 0 for t in tasks])
            result[i] += counts / counts.sum() / len(pop)
    return result


def simulate(
    tasks: list[dict[str, str]], k: int, scenario: str, rng: Any
) -> tuple[Any, Any, Any, Any]:
    """Conditional finite-task estimand, including clipped probabilities and slopes."""
    fs = sorted({t["family"] for t in tasks})
    cs = sorted({t["category"] for t in tasks})
    fi = np.array([fs.index(t["family"]) for t in tasks])
    ci = np.array([cs.index(t["category"]) for t in tasks])
    latent = (
        rng.uniform(-0.08, 0.08, len(fs))[fi]
        + rng.uniform(-0.03, 0.03, len(cs))[ci]
        + rng.uniform(-0.02, 0.02, len(tasks))
    )
    delta = np.zeros(k + 1)
    scales = np.ones(k + 1)
    if scenario == "partial":
        delta[1::2], scales[1::2] = 0.15, 0.75
    elif scenario in {"strong", "missing", "usage"}:
        delta[1:], scales[1:] = 0.15, 0.75
    elif scenario == "boundary":
        delta[1:], scales[1:] = 0.05, 0.90
    slopes = rng.uniform(-0.04, 0.04, (len(fs), k + 1))[fi]
    slopes[:, 0] = 0
    # Null variants have no random slopes: their exact endpoint nulls remain true.
    slopes[:, delta == 0] = 0
    p = np.clip(0.85 + latent[:, None] + delta + slopes, 0, 1)
    common = rng.random((len(tasks), 3, 1))
    u = np.where(
        rng.random((len(tasks), 3, k + 1)) < 0.7, common, rng.random((len(tasks), 3, k + 1))
    )
    accuracy = (u < p[:, None, :]).mean(axis=1)
    # Integer base usage with expected multiplier exactly one; no rounding oracle error.
    base = rng.integers(8000, 12001, (len(tasks), 3, 1))
    usage = (base * scales * rng.choice([0.8, 1.2], (len(tasks), 3, k + 1))).mean(axis=1)
    w = np.array(
        [
            1 / len(cs) / sum(t["category"] == c for t in tasks)
            for c in [t["category"] for t in tasks]
        ]
    )
    truth = w @ (p[:, 1:] - p[:, :1])
    return accuracy, usage, truth, scales[1:]


def evaluate(
    w: Any, point_w: Any, accuracy: Any, usage: Any, k: int, groups: list[str] | None = None
) -> tuple[Any, Any, Any, Any]:
    """Frozen percentile indices, endpoint multiplicity, and practical decision."""
    differences = np.rint((accuracy[:, 1:] - accuracy[:, :1]) * 3) / 3
    a = w @ differences
    a[np.abs(a) < 1e-14] = 0.0
    t = (w @ usage[:, 1:]) / (w @ usage[:, :1])
    tail = 0.05 / (4 * k)
    indices = [int(tail * (len(w) - 1)), int((1 - tail) * (len(w) - 1))]
    ai, ti = np.sort(a, axis=0)[indices], np.sort(t, axis=0)[indices]
    categories = groups or ["all"] * len(accuracy)
    pa = np.array(
        [
            mean(
                mean(float(differences[i, j]) for i in range(len(accuracy)) if categories[i] == c)
                for c in sorted(set(categories))
            )
            for j in range(differences.shape[1])
        ]
    )
    pt = (point_w @ usage[:, 1:]) / (point_w @ usage[:, :1])
    dual = (ai[0] > 0) & (pa >= 0.05) & (ti[1] < 1) & (pt <= 0.9)
    return ai, ti, dual, pa


def run_cell(
    tasks: list[dict[str, str]],
    track: str,
    scenario: str,
    copies: int,
    out: Path,
    n: int = 2401,
    draws: int = 10000,
) -> dict:
    """Atomic per-outer records permit deterministic restart without overwrites."""
    k = 8 if track == "A" else 4
    key = f"{track}-{scenario}-copies{copies}-d{draws}"
    folder = out / key
    folder.mkdir(parents=True, exist_ok=True)
    cats = sorted({t["category"] for t in tasks})
    pw = np.array(
        [1 / len(cats) / sum(x["category"] == t["category"] for x in tasks) for t in tasks]
    )
    configuration = dict(
        metadata_sha256=digest(tasks),
        track=track,
        scenario=scenario,
        copies=copies,
        outer=n,
        draws=draws,
        source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    )
    configuration_path = folder / "configuration.json"
    if configuration_path.exists() and json.loads(configuration_path.read_text()) != configuration:
        raise ValueError(
            "Frozen calibration configuration changed; use a separate output directory"
        )
    configuration_path.write_text(json.dumps(configuration, indent=2) + "\n")
    started = time.monotonic()
    records = []
    for i in range(n):
        path = folder / f"{i:05}.json"
        if path.exists():
            records.append(json.loads(path.read_text()))
            continue
        rng = np.random.default_rng(20261210 + i + 100000 * copies + (track == "B") * 1000000)
        a, t, truth, ratios = simulate(tasks, k, scenario, rng)
        w = weights(tasks, draws, rng)
        ai, ti, dual, _ = evaluate(w, pw, a, t, k, [t["category"] for t in tasks])
        missing_mask = np.zeros_like(a, dtype=bool)
        if scenario == "missing":
            missing_mask[:, 1:] = (a[:, 1:] < 1) & (rng.random(a[:, 1:].shape) < 0.1)
        elif scenario == "usage":
            missing_mask[:, 1:] = (t[:, 1:] > np.median(t[:, 1:])) & (
                rng.random(t[:, 1:].shape) < 0.1
            )
        blocked = bool(np.any(missing_mask))
        null = (truth == 0) & (ratios == 1)
        excluded = (ai[0] > truth) | (ai[1] < truth) | (ti[0] > ratios) | (ti[1] < ratios)
        rec = dict(
            iteration=i,
            affected_task_variants=int(missing_mask.sum()),
            completed=not blocked,
            blocked=blocked,
            any_false_claim=bool(np.any(dual & null)) if not blocked else None,
            null_endpoint_fwer=bool(np.any(excluded & null)) if not blocked else None,
            simultaneous_coverage=bool(not np.any(excluded)) if not blocked else None,
            all_power=bool(np.all(dual)) if not blocked else None,
            first_power=bool(dual[0]) if not blocked else None,
            truth_accuracy=truth.tolist(),
            truth_ratio=ratios.tolist(),
        )
        # Differential MNAR: remove failed treatment receipts / unknown usage. Complete schedule
        # guard blocks inference; neither is entered as successful coverage.
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(rec) + "\n")
        os.replace(temporary, path)
        records.append(rec)
    summary: dict[str, Any] = dict(
        track=track,
        scenario=scenario,
        copies=copies,
        outer=n,
        draws=draws,
        tasks=len(tasks),
        metadata_sha256=digest(tasks),
        elapsed_seconds=time.monotonic() - started,
        completed=sum(r["completed"] for r in records),
        blocked=sum(r["blocked"] for r in records),
    )
    for key in (
        "any_false_claim",
        "null_endpoint_fwer",
        "simultaneous_coverage",
        "all_power",
        "first_power",
    ):
        vals = [r[key] for r in records if r[key] is not None]
        hits = sum(vals)
        summary[key] = dict(
            hits=hits,
            denominator=len(vals),
            estimate=hits / len(vals) if vals else None,
            mc95=wilson(hits, len(vals)),
        )
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main() -> None:
    """Execute preregistered cells sequentially with bounded BLAS concurrency."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=Path("reports/m6-calibration-v2"))
    p.add_argument("--n", type=int, default=2401)
    p.add_argument("--draws", type=int, default=10000)
    args = p.parse_args()
    for track, file in [("A", "formal.json"), ("B", "delegation-formal.json")]:
        for scenario, copies in [
            ("null", 1),
            ("partial", 1),
            ("boundary", 1),
            ("strong", 1),
            ("strong", 2),
            ("strong", 4),
            ("missing", 1),
            ("usage", 1),
        ]:
            result = run_cell(
                metadata(Path("datasets/m6") / file, copies),
                track,
                scenario,
                copies,
                args.output,
                args.n,
                args.draws,
            )
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
