"""Explicit graph truth, family dependence and bounded-inference contracts."""

import pytest

np = pytest.importorskip("numpy")

from playbook.experiments.calibration_graph import (  # noqa: E402
    generate,
    graph,
    intervals,
    percentile,
    point_weights,
)


def test_actual_b_graph_and_truth() -> None:
    tasks = [dict(id=str(i), family=str(i), category="c") for i in range(80)]
    assert graph("B") == [(1, 0), (2, 0), (3, 2), (4, 3)]
    a, t, truth, ratio = generate(tasks, "B", "strong", 0.65, np.random.default_rng(72901))
    assert ratio == pytest.approx([0.75] * 4)
    assert np.all(truth > 0)
    assert truth[3] < truth[0]  # accumulated ceiling, not D4-D0 truth
    _, _, truth, ratio = generate(tasks, "B", "partial", 0.65, np.random.default_rng(72901))
    assert truth[1::2] == pytest.approx([0, 0])
    assert ratio[1::2] == pytest.approx([1, 1])
    w = np.eye(80)
    ai, ti = percentile(w, a, t, "B")
    assert ti.shape == ai.shape == (2, 4)


def test_synchronous_family_mass_and_category_weights() -> None:
    tasks = [dict(id=str(i), family="shared", category=c) for i, c in enumerate(["a", "b", "b"])]
    assert point_weights(tasks) == pytest.approx([0.5, 0.25, 0.25])
    a = np.ones((3, 5))
    t = np.full((3, 5), 10000.0)
    ai, ti, dual = intervals(tasks, a, t, "B", 20000)
    assert np.all(ai[0] == -1) and np.all(ai[1] == 1)
    assert np.all(np.isinf(ti[1])) and not np.any(dual)
    for matrix in (a, t):
        old = matrix[0, 0]
        matrix[0, 0] = np.nan
        with pytest.raises(ValueError, match="Unknown"):
            intervals(tasks, a, t, "B", 20000)
        matrix[0, 0] = old
    with pytest.raises(ValueError, match="bounds"):
        intervals(tasks, a, t, "B", 9999)


def test_deterministic_ceiling_and_null_endpoints() -> None:
    tasks = [dict(id=str(i), family=str(i), category="c") for i in range(100)]
    a, t, truth, _ = generate(tasks, "B", "strong", 1, np.random.default_rng(72901))
    assert np.all(a == 1) and np.all(truth == 0)
    assert not np.any(intervals(tasks, a, t, "B", 20000)[2])


def test_population_oracle_separate_from_conditional_truth() -> None:
    from playbook.experiments.calibration_population import clipped_mean, truth

    assert clipped_mean(0.8, [0.4]) == pytest.approx(0.95)
    assert clipped_mean(0.2, [0.2, 0.2]) == pytest.approx(0.4)
    rng = np.random.default_rng(72901)
    sample = np.minimum(1, 0.83 + rng.uniform(0, 0.16, 400000) + rng.uniform(0, 0.08, 400000))
    assert clipped_mean(0.83, [0.16, 0.08]) == pytest.approx(sample.mean(), abs=0.0006)
    assert truth("B", "partial", 0.65, 2)[1::2] == pytest.approx([0, 0])
    assert np.all(truth("B", "strong", 1, 2) == 0)
