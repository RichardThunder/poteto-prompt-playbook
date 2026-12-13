import json
from pathlib import Path

import pytest

from playbook.config import Settings
from playbook.experiments.b_controlled import freeze, policy, report, workflow
from playbook.experiments.b_controlled_live import compliance, execute
from playbook.experiments.core import Task, load_tasks


def test_controlled_context_only() -> None:
    task = load_tasks(Path("datasets/m6/delegation-development.json"))[0]
    full, narrow = policy(task, "D2"), policy(task, "D3")
    assert full["instruction_prefix"] == narrow["instruction_prefix"]
    assert full["allowed_paths"] == narrow["allowed_paths"]
    assert set(narrow["forced_context_paths"]) < set(full["forced_context_paths"])
    assert policy(task, "D3") == policy(task, "D4")
    assert workflow(task, "D2") == workflow(task, "D3") == workflow(task, "D4")


def test_freeze_and_denominators(tmp_path: Path) -> None:
    plan = freeze(
        Path("datasets/m6/delegation-development.json"),
        Path("prompts/m6/controlled-v1"),
        "test",
        "controlled-development",
    )
    assert len(plan["schedule"]) == 10
    assert {Task.model_validate(t).metadata["split"] for t in plan["tasks"]} == {
        "suitable",
        "unnecessary",
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    assert report(path)["planned"] == 10
    assert all(r["status"] == "not_run" for r in report(path)["slots"])
    with pytest.raises(ValueError, match="acceptance"):
        execute(path, Settings(), "test", "medium", "low")


def test_workflow_is_independent_of_correctness() -> None:
    row = dict(variant="D3", status="success", analysis_tool_calls=0, effort_verified=False)
    assert not compliance(row, [])
    row.update(analysis_tool_calls=1, effort_verified=True)
    child = dict(status="success", usage={"input_tokens": 1}, input_sha256="abc")
    assert compliance(row, [child])
    assert not compliance(row, [child, child])
    child["status"] = "approval_denied"
    assert not compliance(row, [child])


def test_acceptance_binds_original_and_evidence(tmp_path: Path) -> None:
    from playbook.experiments.b_controlled import accept_development

    pilot = tmp_path / "pilot.json"
    previous = tmp_path / "previous.json"
    successor = tmp_path / "successor.json"
    plan = freeze(
        Path("datasets/m6/delegation-development.json"),
        Path("prompts/m6/controlled-v1"),
        "test",
        "controlled-development",
    )
    previous.write_text(json.dumps(plan))
    successor.write_text(json.dumps(plan))
    pilot.write_text(json.dumps({"phase": "controlled-pilot", "schedule": plan["schedule"][:5]}))
    directory = pilot.with_suffix(".run")
    directory.mkdir()
    for slot in plan["schedule"][:5]:
        (directory / (slot["trial"] + ".json")).write_text(
            json.dumps({**slot, "status": "success", "workflow_compliant": True})
        )
    accepted = accept_development(successor, pilot, previous)
    successor.with_suffix(".acceptance.json").write_text(json.dumps(accepted))
    original_pilot = pilot.read_text()
    pilot.write_text("changed")
    with pytest.raises(ValueError, match="evidence changed"):
        execute(successor, Settings(), "test", "medium", "low")
    pilot.write_text(original_pilot)
    plan["budget"] = "changed"
    successor.write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="Original configuration changed"):
        accept_development(successor, pilot, previous)
