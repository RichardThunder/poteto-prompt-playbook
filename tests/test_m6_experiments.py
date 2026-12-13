"""M6 pairing, missingness, isolation and frozen schedule regressions."""

from pathlib import Path

import pytest

from playbook.experiments.core import (
    Receipt,
    freeze,
    grade,
    load_tasks,
    materialize,
    render,
    save_exclusive,
)
from playbook.experiments.statistics import compare

ROOT = Path(__file__).resolve().parents[1]


def sample(delta: bool = False, missing: bool = False) -> list[Receipt]:
    return [
        Receipt(
            trial=f"{t}-{v}",
            task=str(t),
            family=str(t),
            category="code_edit",
            variant=v,
            repeat=0,
            status="success" if v == "T" and delta else "task_failure",
            input_tokens=None if missing else (80 if v == "T" and delta else 100),
            output_tokens=0,
            cached_input_tokens=50,
        )
        for t in range(8)
        for v in ("B", "T")
    ]


def test_effect_and_null() -> None:
    effect = compare(sample(True), "T", draws=500)
    assert effect["dual_benefit"] and effect["token_ratio"] == 0.8
    null = compare(sample(), "T", draws=500)
    assert null["accuracy_delta"] == 0 and null["token_ratio"] == 1
    assert not null["dual_benefit"]


def test_missing_and_pair_failure() -> None:
    result = compare(sample(True, True), "T", draws=500)
    assert result["token_interval"] is None and not result["dual_benefit"]
    with pytest.raises(ValueError, match="Incomplete"):
        compare(sample()[:-1], "T")
    with pytest.raises(ValueError, match="Duplicate"):
        compare(sample() + sample()[:1], "T")


def test_zero_baseline_degenerate() -> None:
    rows = [r.model_copy(update={"input_tokens": 0}) for r in sample()[:2]]
    result = compare(rows, "T", draws=100)
    assert result["degenerate"] and result["token_ratio"] is None


def test_plan_and_isolation(tmp_path: Path) -> None:
    tasks = load_tasks(ROOT / "datasets/m6/development.json")
    plan = freeze(tasks, ROOT / "prompts/m6", formal=False, seed=6)
    assert len(plan["schedule"]) == 360
    assert plan == freeze(tasks, ROOT / "prompts/m6", formal=False, seed=6)
    materialize(tasks[0], tmp_path, plan["skills"])
    assert {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()} == set(
        tasks[0].files
    ) | {"skills.md"}
    assert not grade(tasks[0], tmp_path)
    save_exclusive(tmp_path / "receipt.json", {"state": "first"})
    with pytest.raises(FileExistsError):
        save_exclusive(tmp_path / "receipt.json", {"state": "second"})
    with pytest.raises(Exception, match="120"):
        freeze(tasks, ROOT / "prompts/m6", formal=True, seed=6)


def test_factor_differences() -> None:
    root = ROOT / "prompts/m6"
    assert render("T", root) == render("B", root).replace(
        "\nSkills:", (root / "tools.md").read_text() + "\nSkills:"
    )
    assert (root / "skills.md").read_text() in render("B", root)
    assert (root / "skills.md").read_text() not in render("S", root)
    assert "skills.md" in render("S", root)


def test_offline_execution_recovery(tmp_path: Path) -> None:
    from playbook.experiments.core import digest
    from playbook.experiments.execution import execute_offline

    tasks = load_tasks(ROOT / "datasets/m6/development.json")
    plan = freeze(tasks, ROOT / "prompts/m6", formal=False, seed=6)
    plan["schedule"] = plan["schedule"][:1]
    plan["sha256"] = digest({k: v for k, v in plan.items() if k != "sha256"})
    calls = []

    def adapter(task, prompt, workspace):
        assert task.expected == {}
        assert not (workspace / "answer.txt").exists()
        calls.append(task.id)
        return Receipt(
            trial="placeholder",
            task=task.id,
            family=task.family,
            category=task.category,
            variant="B",
            repeat=0,
            status="success",
            offline=True,
        )

    first = execute_offline(plan, tmp_path, adapter)
    second = execute_offline(plan, tmp_path, adapter)
    assert first == second
    assert len(calls) == 1
    assert first["statuses"] == {"task_failure": 1}


def test_factorial_known_effect_and_incomplete() -> None:
    from playbook.experiments.statistics import factorial, power_simulation

    variants = ("B", "T", "S", "V", "TS", "TV", "SV", "TSV")
    rows = [
        Receipt(
            trial=f"{t}-{v}",
            task=str(t),
            family=str(t),
            category="code_edit",
            variant=v,
            repeat=0,
            status="success" if "T" in v else "task_failure",
            input_tokens=100,
            output_tokens=1,
        )
        for t in range(4)
        for v in variants
    ]
    result = factorial(rows, draws=100)
    assert result["contrasts"]["T"]["effect"] == 1
    assert result["contrasts"]["TS"]["effect"] == 0
    assert not factorial(rows[:-1], draws=100)["available"]
    assert not power_simulation(rows, "T")["available"]
