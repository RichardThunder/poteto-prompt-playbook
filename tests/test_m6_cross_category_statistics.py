"""Synthetic receipts validate inference mechanics, never model benefits."""

import random
from pathlib import Path

import pytest

from playbook.experiments.core import Receipt, freeze, load_tasks
from playbook.experiments.statistics import _resamples, compare, report

ROOT = Path(__file__).resolve().parents[1]


def receipts() -> list[Receipt]:
    return [
        Receipt(
            trial=f"{c}-{t}-{v}",
            task=f"{c}-{t}",
            family=f"f{t % 2}",
            category=c,
            variant=v,
            repeat=0,
            status="success" if v == "T" and c == "a" else "task_failure",
            input_tokens=100 if v == "B" else 80,
            output_tokens=0,
        )
        for c, n in (("a", 6), ("b", 2))
        for t in range(n)
        for v in ("B", "T")
    ]


def test_synchronous_draws_and_seed() -> None:
    population = {"a": ["shared", "a"], "b": ["shared", "b"]}
    samples, rejected = _resamples(population, 100, random.Random(41))
    assert (samples, rejected) == _resamples(population, 100, random.Random(41))
    assert rejected > 0
    assert any(s["a"].count("shared") > 1 for s in samples)
    assert all(s["a"].count("shared") == s["b"].count("shared") for s in samples)
    assert all(all(s.values()) for s in samples)


def test_equal_category_estimate_and_blockers() -> None:
    rows = receipts()
    result = compare(rows, "T", draws=100)
    assert result == compare(rows, "T", draws=100)
    assert result["schema_version"] == "m6-analysis-3"
    assert result["accuracy_delta"] == 0.5
    assert result["token_ratio"] == 0.8
    assert result["accuracy_interval"] == [0.5, 0.5]
    with pytest.raises(ValueError, match="Duplicate"):
        compare([*rows, rows[0]], "T", draws=100)
    with pytest.raises(ValueError, match="Incomplete"):
        compare(rows[:-1], "T", draws=100)
    unknown = [r.model_copy(update={"input_tokens": None}) for r in rows]
    result = compare(unknown, "T", draws=100)
    assert result["token_interval"] is None
    assert not result["dual_benefit"] and not result["noninferior_savings"]
    rows[0] = rows[0].model_copy(update={"status": "not_run"})
    with pytest.raises(ValueError, match="Incomplete"):
        compare(rows, "T", draws=100)


def test_formal_metadata_report_and_missing_slots() -> None:
    tasks = load_tasks(ROOT / "datasets/m6/formal.json")
    plan = freeze(tasks, ROOT / "prompts/m6", formal=True, seed=6)
    metadata = {t.id: t for t in tasks}
    rows = [
        Receipt(
            **s,
            family=metadata[s["task"]].family,
            category=metadata[s["task"]].category,
            status="task_failure",
            input_tokens=100,
            output_tokens=0,
            offline=True,
        )
        for s in plan["schedule"]
    ]
    result = report(plan, rows, draws=100)
    assert result["observed"] == 120 * 9 * 3
    assert all(c["schema_version"] == "m6-analysis-3" for c in result["comparisons"].values())
    assert not any(c["dual_benefit"] for c in result["comparisons"].values())
    assert result["factorial"]["schema_version"] == "m6-factorial-3"
    assert not result["factorial"]["confirmatory"]
    assert report(plan, rows[:-1], draws=100)["comparisons"] == {}


def test_nonconstant_intervals_and_legacy_schema() -> None:
    rows = [
        r.model_copy(
            update={
                "status": "success" if r.variant == "T" and r.family == "f0" else "task_failure"
            }
        )
        for r in receipts()
    ]
    first = compare(rows, "T", draws=200, seed=17)
    assert first == compare(rows, "T", draws=200, seed=17)
    assert first["accuracy_interval"] == [0, 1]
    legacy = [r.model_copy(update={"family": f"{r.category}-{r.family}"}) for r in rows]
    assert compare(legacy, "T", draws=100)["schema_version"] == "m6-analysis-2"


def test_degenerate_family_blocks_inference() -> None:
    rows = [
        r.model_copy(
            update={"family": "only", "status": "success" if r.variant == "T" else "task_failure"}
        )
        for r in receipts()
    ]
    result = compare(rows, "T", draws=100)
    assert result["accuracy_delta"] == 1
    assert result["accuracy_interval"] == [1, 1]
    assert result["degenerate"] and result["inference_blocked_reason"]
    assert not result["dual_benefit"] and not result["noninferior_savings"]
