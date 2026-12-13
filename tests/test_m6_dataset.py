"""Host-only reference fixtures and negative controls; never materialized for models."""

import json
import runpy
from pathlib import Path

import pytest

from playbook.eval.sandbox import run_sandbox_command
from playbook.experiments.core import freeze, grade, load_tasks, materialize

ROOT = Path(__file__).resolve().parents[1]
TASKS = load_tasks(ROOT / "datasets/m6/development.json")


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_reference_and_negative(task, tmp_path: Path) -> None:
    materialize(task, tmp_path, "")
    assert not grade(task, tmp_path)
    if task.category != "code_edit":
        solver = runpy.run_path(str(ROOT / "datasets/m6/reference.py"))["solve"]
        answer = solver(task.id, task.files)
        (tmp_path / "answer.txt").write_text(answer)
        assert grade(task, tmp_path)
    for name, source in task.expected.items():
        (tmp_path / name).write_text(source)
    assert grade(task, tmp_path)
    name = task.hidden_verifier.path
    (tmp_path / name).write_text("def broken(): pass\n" if name.endswith(".py") else "WRONG\n")
    assert not grade(task, tmp_path)
    (tmp_path / name).unlink()
    assert not grade(task, tmp_path)
    (tmp_path / name).symlink_to(ROOT / "pyproject.toml")
    assert not grade(task, tmp_path)


@pytest.mark.parametrize(
    "index,source",
    [
        (0, "def unique(xs):\n r=[]\n for x in xs:\n  if x not in r: r.append(x)\n return r\n"),
        (
            1,
            "def clamp(x, low, high):\n if x < low: return low\n"
            " if x > high: return high\n return x\n",
        ),
        (2, "def mean(xs):\n if len(xs)==0: return None\n return sum(xs)/len(xs)\n"),
        (3, "def lookup(d,k):\n return d[k] if k in d else None\n"),
        (
            4,
            "def remove_suffix(s,suffix):\n"
            " return s[:-len(suffix)] if suffix and s.endswith(suffix) else s\n",
        ),
    ],
)
def test_equivalent_implementations(index: int, source: str, tmp_path: Path) -> None:
    (tmp_path / "solution.py").write_text(source)
    assert grade(TASKS[index], tmp_path)


def test_side_effect_containment(tmp_path: Path) -> None:
    sentinel = tmp_path / "outside"
    candidate = tmp_path / "solution.py"
    candidate.write_text(
        f"open({str(sentinel)!r},'w').write('unsafe')\ndef unique(xs): return xs\n"
    )
    assert not grade(TASKS[0], tmp_path)
    assert not sentinel.exists()
    candidate.write_text('import socket\nsocket.create_connection(("1.1.1.1",80),timeout=.2)\n')
    assert not grade(TASKS[0], tmp_path)
    candidate.write_text("while True: pass\n")
    assert not grade(TASKS[0], tmp_path)


def test_frozen_sources_and_long_inputs(tmp_path: Path) -> None:
    plan = freeze(TASKS, ROOT / "prompts/m6", formal=False, seed=1)
    assert len(plan["schedule"]) == 360
    for task in TASKS:
        folder = tmp_path / task.id
        folder.mkdir()
        materialize(task, folder, plan["skills"])
        assert not (folder / "expected").exists()
        assert not (folder / "answer.txt").exists()
        assert task.hidden_verifier is not None
        if task.category == "long_context":
            assert sum(len(x) for x in task.files.values()) > 50000
        if task.category == "multi_step_tools":
            assert len(task.files) >= 3
    assert "hidden_verifier" not in json.dumps(TASKS[0].files)


def test_visible_checks(tmp_path: Path) -> None:
    for task in TASKS[:5]:
        folder = tmp_path / task.id
        folder.mkdir()
        materialize(task, folder, "")
        code, _, _ = run_sandbox_command(folder, ["python", "solution.py"], 3)
        assert (code != 0) == (task.metadata["development_check"] == "detects_initial_fault")


@pytest.mark.parametrize(
    "text,passes",
    [
        (' { "present" : null } \n', True),
        ('{"present":""}', False),
        ("{}", False),
        ('{"present":null,"missing":null}', False),
    ],
)
def test_null_semantics(text: str, passes: bool, tmp_path: Path) -> None:
    (tmp_path / "answer.txt").write_text(text)
    assert grade(TASKS[15], tmp_path) is passes


@pytest.mark.parametrize(
    "source",
    [
        "import sys; sys.exit(0)",
        "import sys; sys.exit(1)",
        "import os; os._exit(0)",
        "def unique(xs): pass",
        'print("true"); raise SystemExit(0)',
        'open("check.py","w").write("print(True)"); raise SystemExit(0)',
    ],
)
def test_candidate_cannot_report_own_verdict(source: str, tmp_path: Path) -> None:
    (tmp_path / "solution.py").write_text(source)
    assert not grade(TASKS[0], tmp_path)


def test_strict_boolean_types(tmp_path: Path) -> None:
    from playbook.experiments.verifiers import strict_equal

    assert not strict_equal(True, 1)
    assert not strict_equal({"x": [False]}, {"x": [0]})
    (tmp_path / "solution.py").write_text("def lookup(d,k): return 0 if k in d else None")
    assert not grade(TASKS[3], tmp_path)
