"""Vectorized endpoint equivalence to frozen comparison on identical draws."""

import pytest

from playbook.experiments import b_compare, statistics
from playbook.experiments.calibration import generate, metadata

np = pytest.importorskip("numpy")


@pytest.mark.parametrize("track", ["A", "B"])
@pytest.mark.parametrize("scenario", ["null", "target", "strong"])
def test_frozen_equivalence(track: str, scenario: str) -> None:
    from pathlib import Path

    from playbook.experiments.calibration_joint import evaluate, fixed_weights

    file = "formal.json" if track == "A" else "delegation-formal.json"
    tasks = metadata(Path("datasets/m6") / file)
    rows = generate(tasks, scenario=scenario, baseline=0.85, seed=17)
    a, t = [], []
    for task in tasks:
        selected = [r for r in rows if r.task == task["id"]]
        a.append(
            [sum(r.status == "success" for r in selected if r.variant == v) / 3 for v in ("B", "X")]
        )
        t.append([sum(r.tokens or 0 for r in selected if r.variant == v) / 3 for v in ("B", "X")])
    w = fixed_weights(tasks, 501, 42)
    cats = {t["category"] for t in tasks}
    pw = np.array(
        [1 / len(cats) / sum(x["category"] == t["category"] for x in tasks) for t in tasks]
    )
    ai, ti, dual, _ = evaluate(
        w, pw, np.array(a), np.array(t), 8 if track == "A" else 4, [t["category"] for t in tasks]
    )
    result = (statistics.compare if track == "A" else b_compare.compare)(
        rows, "X", draws=501, seed=42
    )
    assert ai[:, 0] == pytest.approx(result["accuracy_interval"])
    assert ti[:, 0] == pytest.approx(result["token_interval"])
    assert bool(dual[0]) == result["dual_benefit"]


def test_clipped_truth_and_shared_null() -> None:
    from pathlib import Path

    from playbook.experiments.calibration_joint import simulate

    tasks = metadata(Path("datasets/m6/formal.json"))
    _, _, truth, ratios = simulate(tasks, 8, "partial", np.random.default_rng(77))
    assert np.all(truth[1::2] == 0)
    assert np.all(ratios[1::2] == 1)
    assert np.all(truth[::2] > 0)
    assert np.any(np.abs(truth[::2] - 0.15) > 0.001)


def test_missing_not_coverage(tmp_path) -> None:
    from playbook.experiments.calibration_joint import run_cell

    tasks = [dict(id=str(i), family=str(i), category="c") for i in range(100)]
    result = run_cell(tasks, "B", "missing", 1, tmp_path, n=2, draws=100)
    assert result["blocked"] == 2
    assert result["simultaneous_coverage"]["denominator"] == 0
    with pytest.raises(ValueError, match="configuration changed"):
        run_cell(tasks, "B", "missing", 1, tmp_path, n=3, draws=100)
