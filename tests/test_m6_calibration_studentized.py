"""V4 degeneracy, actual contrasts, weighting and unknown-data contracts."""

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from playbook.experiments.calibration_graph import generate, point_weights  # noqa: E402
from playbook.experiments.calibration_studentized import intervals  # noqa: E402


def test_paired_contrasts_and_unknown() -> None:
    tasks = [dict(id=str(i), family=str(i), category=str(i % 2)) for i in range(400)]
    a, u, _, _ = generate(tasks, "B", "strong", 0.65, np.random.default_rng(47))
    ai, ti, dual = intervals(tasks, a, u, "B")
    pw = point_weights(tasks)
    for j, (x, y) in enumerate([(1, 0), (2, 0), (3, 2), (4, 3)]):
        assert ai[:, j].mean() == pytest.approx(pw @ (a[:, x] - a[:, y]))
        assert ti[0, j] < (pw @ u[:, x]) / (pw @ u[:, y]) < ti[1, j]
    assert dual[:2].all()
    u[0, 0] = np.nan
    with pytest.raises(ValueError, match="Unknown"):
        intervals(tasks, a, u, "B")


def test_zero_variance_is_uninformative() -> None:
    tasks = [dict(id=str(i), family=str(i), category="x") for i in range(20)]
    ai, ti, dual = intervals(tasks, np.ones((20, 5)), np.ones((20, 5)), "B")
    assert np.all(ai[0] == -1) and np.all(ai[1] == 1)
    assert np.all(np.isinf(ti[1])) and not dual.any()


def test_shared_family_is_not_split() -> None:
    tasks = [dict(id=str(i), family="shared", category=str(i % 2)) for i in range(20)]
    with pytest.raises(ValueError, match="families"):
        intervals(tasks, np.ones((20, 5)), np.ones((20, 5)), "B")


def test_fixed_category_weights_with_unequal_family_sizes() -> None:
    tasks = [
        dict(id="a", family="f1", category="a"),
        dict(id="b", family="f1", category="b"),
        dict(id="c", family="f2", category="b"),
        dict(id="d", family="f3", category="b"),
    ]
    a = np.zeros((4, 5))
    a[:, 1] = [1, 0, 0, 0]
    u = np.arange(20).reshape(4, 5) + 1.0
    ai, _, _ = intervals(tasks, a, u, "B")
    assert ai[:, 0].mean() == pytest.approx(0.5)
    with pytest.raises(ValueError, match="Incomplete"):
        intervals(tasks, a[:, :4], u, "B")
    u[0, 0] = -1
    with pytest.raises(ValueError, match="Invalid"):
        intervals(tasks, a, u, "B")
