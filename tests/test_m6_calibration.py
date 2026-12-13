"""Independent offline calibration contracts, not evidence of real model benefit."""

from pathlib import Path

import pytest

from playbook.experiments.calibration import generate, metadata, run, wilson
from playbook.experiments.statistics import compare


def test_metadata_preserves_incidence() -> None:
    path = Path("datasets/m6/formal.json")
    tasks = metadata(path)
    assert len(tasks) == 120
    assert len({t["family"] for t in tasks}) == 51
    assert len({t["family"] for t in metadata(path, 2)}) == 102
    assert any(
        len({t["category"] for t in tasks if t["family"] == f}) > 1
        for f in {t["family"] for t in tasks}
    )


def test_generation_and_real_decision() -> None:
    tasks = metadata(Path("datasets/m6/delegation-formal.json"))
    assert len({t["family"] for t in tasks}) == 20
    rows = generate(tasks, scenario="null", baseline=0.85, seed=42)
    assert rows == generate(tasks, scenario="null", baseline=0.85, seed=42)
    assert len(rows) == 480
    assert any(r.status == "task_failure" for r in rows)
    assert any(r.status == "success" for r in rows)
    unknown = [r.model_copy(update={"input_tokens": None}) for r in rows]
    result = compare(unknown, "X", draws=100)
    assert result["token_interval"] is None
    assert not result["dual_benefit"]


def test_intervals_and_validation() -> None:
    assert wilson(0, 20)[1] > 0.1
    assert wilson(20, 20)[0] < 0.9
    with pytest.raises(ValueError):
        run(Path("missing"), track="A", simulations=0, draws=100, seed=6)


def test_full_schedule_missing_blocks_and_usage_unknown() -> None:
    result = run(
        Path("datasets/m6/delegation-formal.json"),
        track="B",
        simulations=1,
        draws=100,
        seed=20261210,
        baselines=(0.85,),
        missing_modes=("usage", "receipt"),
    )
    assert not result["adequacy_established"]
    assert not result["precision_adequate"]
    for cell in result["records"]:
        if cell["missing"] == "receipt":
            assert cell["counts"]["blocked"] == 1
        else:
            assert cell["counts"]["unknown_usage"] == 1
            assert cell["counts"]["dual_benefit"] == 0
            assert cell["effective_draws"] == 100
