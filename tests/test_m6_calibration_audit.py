"""Independent oracle regression without live evaluation."""

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from playbook.experiments.calibration_audit import integrated  # noqa: E402
from playbook.experiments.calibration_population import clipped_mean, truth  # noqa: E402


def test_analytic_clipping() -> None:
    assert clipped_mean(0.2, [0.2]) == pytest.approx(0.3)
    assert clipped_mean(0.9, [0.2]) == pytest.approx(0.975)


@pytest.mark.parametrize("scenario", ["null", "partial", "boundary", "strong"])
@pytest.mark.parametrize("baseline", [0.65, 0.85, 1])
def test_sequential_clipping_matches_integrated_oracle(scenario: str, baseline: float) -> None:
    assert (
        np.max(np.abs(integrated("B", scenario, baseline) - truth("B", scenario, baseline, 2)))
        < 2e-6
    )
