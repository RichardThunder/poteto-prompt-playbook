"""Candidate integrity and reference checks, without model calls."""

import importlib.util
import json
from collections import Counter
from pathlib import Path

from playbook.experiments.core import grade, load_tasks
from playbook.experiments.delegation import freeze, policy

ROOT = Path(__file__).parents[1]
DATA = ROOT / "datasets/m6/delegation-formal.json"


def test_candidates(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "b_formal_reference", DATA.with_name("delegation-formal-reference.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tasks = load_tasks(DATA)
    assert module.build() == json.loads(DATA.read_text())
    assert len(tasks) == 80
    assert len({t.family for t in tasks}) == 20
    assert len({t.metadata["mechanism"] for t in tasks}) == 20
    assert Counter(t.metadata["split"] for t in tasks) == {"suitable": 40, "unnecessary": 40}
    for task in tasks:
        assert not grade(task, tmp_path)
        answer = module.solve(task.model_dump())
        artifact = tmp_path / "result.json"
        artifact.write_text(json.dumps(answer, indent=3, sort_keys=True))
        assert grade(task, tmp_path)
        artifact.write_text("{}")
        assert not grade(task, tmp_path)
        artifact.unlink()
        assert policy(task, "D2")["allowed_paths"] == policy(task, "D3")["allowed_paths"]
        assert set(json.loads(task.metadata["necessary_paths"])) < set(task.files)
        assert task.metadata["worker_instruction"] == task.instruction
        assert "reference" not in " ".join(task.files)


def test_formal_freeze():
    plan = freeze(DATA, ROOT / "prompts/m6/delegation", phase="formal")
    assert len(plan["schedule"]) == 1200
    assert plan["review_status"] == "candidate"
    assert not plan["power_established"]
    assert plan["family_count"] == 20
    assert Counter((s["task"], s["variant"]) for s in plan["schedule"]) == {
        (t["id"], v): 3 for t in plan["tasks"] for v in ("D0", "D1", "D2", "D3", "D4")
    }


def test_development_default_unchanged():
    plan = freeze(DATA.with_name("delegation-development.json"), ROOT / "prompts/m6/delegation")
    assert len(plan["schedule"]) == 200
    assert plan["phase"] == "development"


def test_candidate_live_blocked(tmp_path, monkeypatch):
    import sys

    import pytest

    from playbook.experiments.delegation import main

    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(freeze(DATA, ROOT / "prompts/m6/delegation", phase="formal")))
    monkeypatch.setattr(sys, "argv", ["delegation", "live", "--output", str(plan_path)])
    with pytest.raises(ValueError, match="independent acceptance"):
        main()


def test_reference_against_independent_hand_calculations():
    """Independent oracles prevent generator/reference agreement hiding wrong math."""
    spec = importlib.util.spec_from_file_location(
        "b_formal_oracles", DATA.with_name("delegation-formal-reference.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    expected = {
        "merge": {"merged": {"x": 2, "y": 3, "z": None}, "conflicts": []},
        "migration": {"service": "search", "port": 443, "tls": True},
        "causal": ["a"],
        "schedule": {"finish": {"a": 3, "b": 5, "c": 7}, "makespan": 7},
        "constraints": ["01", "10"],
        "bom": {"chip": 12, "pin": 16, "case": 2},
        "ledger": {"balances": {"cash": 0}, "rejected": ["r2"]},
        "citations": {"valid": ["a"], "invalid": ["b"]},
        "rewrite": ["/y/c", "/ab/c", "/x"],
        "retention": ["b"],
        "luhn": [True, False],
        "glob": [0, 1, 0],
        "unicode": {"normalized": ["é", "é", " A "], "changed": [0]},
        "bits": {"low": 11, "high": 10},
        "roman": [4, 9, 40, 90],
        "brackets": [True, False, True],
        "fraction": ["2/1", "-3/2"],
        "fold": [["subject", "hello world"], ["x-id", "one"], ["x-id", "two"]],
        "bitmap": ["da", "eb", "fc"],
        "ranges": [2, 0, 2, 1, 4],
    }
    assert set(expected) == set(module.RULES)
    for mechanism, oracle in expected.items():
        assert module.evaluate(mechanism, module.CASES[mechanism][0]) == oracle
    # Boundary/error oracles independent of generated hidden expectations.
    assert module.evaluate("merge", module.CASES["merge"][1]) == {"merged": {}, "conflicts": ["x"]}
    assert module.evaluate("causal", module.CASES["causal"][2]) == ["a"]
    assert module.evaluate("schedule", module.CASES["schedule"][1]) == {"error": "cycle"}
    assert module.evaluate("constraints", module.CASES["constraints"][2]) == [""]
    assert module.evaluate("bom", module.CASES["bom"][2]) == {"error": "cycle"}
    assert module.evaluate("fraction", module.CASES["fraction"][1]) == [None, None]
    assert module.evaluate("fold", module.CASES["fold"][1]) == {"error": "syntax"}
    assert module.evaluate("bitmap", module.CASES["bitmap"][3]) == []


def test_private_expectations_do_not_drive_reference(tmp_path):
    import copy

    spec = importlib.util.spec_from_file_location(
        "b_formal_derivation", DATA.with_name("delegation-formal-reference.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    task = next(t.model_dump() for t in load_tasks(DATA) if t.id == "bf-schedule-1")
    changed = copy.deepcopy(task)
    changed["hidden_verifier"]["value"] = "poisoned hidden answer"
    inputs = json.loads(changed["files"]["case-a.json"])
    inputs[0]["duration"] = 10
    changed["files"]["case-a.json"] = json.dumps(inputs)
    answer = module.solve(changed)
    assert answer["case-a.json"]["makespan"] == 12
    assert module.solve(task)["case-a.json"]["makespan"] == 7
    # Same keys and valid JSON are insufficient for semantic acceptance.
    candidate = {k: {"poison": True} for k in task["hidden_verifier"]["value"]}
    (tmp_path / "result.json").write_text(json.dumps(candidate))
    from playbook.experiments.core import Task

    assert not grade(Task.model_validate(task), tmp_path)
