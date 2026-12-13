"""Offline host-only formal candidate audit; no real model calls."""

import json
import runpy
from collections import Counter
from pathlib import Path

import pytest

from playbook.eval.sandbox import run_sandbox_command
from playbook.experiments.core import freeze, grade, load_tasks, materialize

ROOT = Path(__file__).resolve().parents[1]
TASKS = load_tasks(ROOT / "datasets/m6/formal.json")
SOLVE = runpy.run_path(str(ROOT / "datasets/m6/formal_reference.py"))["solve"]


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_reference_negative_missing_and_checks(task, tmp_path: Path) -> None:
    materialize(task, tmp_path, "")
    assert not grade(task, tmp_path)
    code, _, _ = run_sandbox_command(tmp_path, ["python", "check.py"], 3)
    assert (code != 0) == (task.metadata["development_check"] == "detects_initial_fault")
    path = tmp_path / task.hidden_verifier.path
    path.write_text(SOLVE(task))
    assert grade(task, tmp_path)
    code, _, _ = run_sandbox_command(tmp_path, ["python", "check.py"], 3)
    assert code == 0
    path.write_text("def transform(*args): return 'wrong'\n" if path.suffix == ".py" else '"wrong"')
    assert not grade(task, tmp_path)
    path.unlink()
    assert not grade(task, tmp_path)
    path.symlink_to(ROOT / "pyproject.toml")
    assert not grade(task, tmp_path)


def test_balanced_inventory_and_private_materialization(tmp_path: Path) -> None:
    assert Counter(t.category for t in TASKS) == dict.fromkeys(
        ["code_edit", "multi_step_tools", "long_context", "error_boundary"], 30
    )
    development = load_tasks(ROOT / "datasets/m6/development.json")
    assert not {t.id for t in TASKS} & {t.id for t in development}
    assert not {t.metadata["operation"] for t in TASKS} & {t.family for t in development}
    assert len({t.family for t in TASKS}) == 51
    for task in TASKS:
        folder = tmp_path / task.id
        folder.mkdir()
        materialize(task, folder, "")
        assert set(p.name for p in folder.iterdir()) == set(task.files) | {"skills.md"}
        assert "formal_reference" not in json.dumps(task.files)
        assert task.hidden_verifier is not None
        if task.category == "long_context":
            assert sum(map(len, task.files.values())) > 100000
        if task.category == "multi_step_tools":
            assert len(task.files) >= 4
    plan = freeze(TASKS, ROOT / "prompts/m6", formal=True, seed=119)
    assert len(plan["schedule"]) == 3240


@pytest.mark.parametrize(
    "task", [t for t in TASKS if t.category == "code_edit"], ids=lambda t: t.id
)
def test_equivalent_wrapper(task, tmp_path: Path) -> None:
    # Different source, same contract. The checker must compare behavior.
    source = SOLVE(task).replace("def transform(", "def implementation(", 1)
    source += "\ndef transform(*args):\n    return implementation(*args)\n"
    (tmp_path / "solution.py").write_text(source)
    assert grade(task, tmp_path)
