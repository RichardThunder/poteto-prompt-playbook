import json
from pathlib import Path

from playbook.experiments.core import grade, load_tasks, materialize
from playbook.experiments.delegation import freeze, policy

ROOT = Path(__file__).parents[1]
DATA = ROOT / "datasets/m6/delegation-development.json"


def test_balanced_frozen_matrix() -> None:
    plan = freeze(DATA, ROOT / "prompts/m6/delegation")
    assert len(plan["schedule"]) == 200
    assert plan == freeze(DATA, ROOT / "prompts/m6/delegation")
    for task in load_tasks(DATA):
        full, narrow = policy(task, "D2"), policy(task, "D3")
        assert full["allowed_paths"] == narrow["allowed_paths"]
        assert set(narrow["forced_context_paths"]) < set(full["forced_context_paths"])
        assert policy(task, "D3") == policy(task, "D4")
        assert "hidden_verifier" not in json.dumps(full)
        assert "expected" not in json.dumps(full)


def test_every_reference_passes_and_missing_or_wrong_fails(tmp_path: Path) -> None:
    refs = json.loads(DATA.with_name("delegation-development-reference.json").read_text())
    for task in load_tasks(DATA):
        root = tmp_path / task.id
        root.mkdir()
        materialize(task, root, "same tools")
        assert not grade(task, root)
        (root / "result.json").write_text(refs[task.id]["result.json"])
        assert grade(task, root)
        (root / "result.json").write_text('{"wrong": true}')
        assert not grade(task, root)


def test_offline_executor_variants_and_resume(tmp_path: Path, monkeypatch) -> None:
    from playbook.config import Settings
    from playbook.eval.models import TrialExecution
    from playbook.experiments import b_live
    from playbook.experiments.core import digest
    from playbook.experiments.execution import atomic_publish

    plan = freeze(DATA, ROOT / "prompts/m6/delegation")
    task = plan["tasks"][0]
    plan["schedule"] = [
        dict(trial=f"probe-{v}", task=task["id"], variant=v, repeat=0)
        for v in ("D0", "D1", "D2", "D3", "D4")
    ]
    plan["sha256"] = digest({k: v for k, v in plan.items() if k != "sha256"})
    path = tmp_path / "plan.json"
    atomic_publish(path, plan)
    monkeypatch.setattr(b_live, "configuration", lambda *args: {"model": "test"})
    calls = []

    def runner(settings, root, prompt, model, **kwargs):
        # A protocol stub, deliberately produces no answer. Every variant fails grading.
        assert "hidden_verifier" not in prompt and "expected" not in prompt
        calls.append(kwargs)
        return TrialExecution(status="ok")

    monkeypatch.setattr(b_live, "run_codex_stream", runner)
    settings = Settings(m6_unlimited_budget=True, model_token_prices={"test": (1, 1, 1)})
    b_live.execute(path, settings, "test", "high", "low")
    assert len(calls) == 5
    assert calls[0]["worker_config"] is None and not calls[0]["delegate"]
    assert calls[1]["delegate"]
    configs = [json.loads(c["worker_config"].read_text()) for c in calls[2:]]
    assert [c["worker_effort"] for c in configs] == ["high", "high", "low"]
    assert configs[1]["context_policy"] == configs[2]["context_policy"]
    assert (
        configs[0]["context_policy"]["allowed_paths"]
        == configs[1]["context_policy"]["allowed_paths"]
    )
    b_live.execute(path, settings, "test", "high", "low")
    assert len(calls) == 5


def test_b_comparison_unknown_and_known_effect() -> None:
    from playbook.experiments.b_compare import compare
    from playbook.experiments.core import Receipt

    rows = []
    for i in range(20):
        for v in ("B", "D2"):
            rows.append(
                Receipt(
                    trial=f"{i}-{v}",
                    task=str(i),
                    family=str(i),
                    category=str(i % 2),
                    variant=v,
                    repeat=0,
                    status="success" if v == "D2" else "task_failure",
                    input_tokens=80 if v == "D2" else 100,
                    output_tokens=0,
                )
            )
    result = compare(rows, "D2", draws=100)
    assert result["dual_benefit"] and result["comparisons"] == 4
    rows[0] = rows[0].model_copy(update={"input_tokens": None})
    assert not compare(rows, "D2", draws=100)["dual_benefit"]


def test_resume_dependency_and_effort_guards(tmp_path: Path, monkeypatch) -> None:
    import pytest

    from playbook.config import Settings
    from playbook.experiments import b_live
    from playbook.experiments.core import digest
    from playbook.experiments.execution import atomic_publish

    plan = freeze(DATA, ROOT / "prompts/m6/delegation")
    path = tmp_path / "plan.json"
    atomic_publish(path, plan)
    settings = Settings()
    with pytest.raises(ValueError, match="lower"):
        b_live.execute(path, settings, "test", "low", "high")
    with pytest.raises(ValueError, match="Unsupported"):
        b_live.execute(path, settings, "test", "high", "invented")
    changed = dict(plan["dependencies"])
    assert "eval/workers.py" in changed and "eval/delegate_mcp.py" in changed
    changed["eval/workers.py"] = digest("changed")
    monkeypatch.setattr(b_live, "dependency_hashes", lambda: changed)
    with pytest.raises(ValueError, match="dependencies"):
        b_live.execute(path, settings, "test", "high", "low")
