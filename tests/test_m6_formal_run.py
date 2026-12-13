"""Full heldout preparation remains offline and inference decisions stay blocked."""

from pathlib import Path

from playbook.experiments.formal_run import prepare


def test_complete_fixed_protocol():
    root = Path(__file__).resolve().parents[1]
    manifest = prepare(root, "configured-model")
    a, b = (manifest["plans"][k] for k in ("A", "B"))
    assert len(a["schedule"]) == 3240
    assert len(b["schedule"]) == 1200
    assert len(b["tasks"]) == 80
    assert b["phase"] == "controlled-fixed-heldout-v1"
    for track, count in (("A", 51), ("B", 20)):
        audit = manifest["audit"][track]
        assert audit["machine_acceptance"]
        assert audit["families"] == count
        assert not audit["independent_samples"]
    assert not manifest["original_confirmatory_goal_completed"]
    for key in ("population_confirmation", "dual_benefit", "noninferiority"):
        assert manifest[key]["status"] == "blocked"


def test_missing_slots_have_bounds(tmp_path):
    from playbook.experiments.formal_run import describe

    plan = {
        "tasks": [{"id": "q", "category": "one"}],
        "schedule": [
            dict(trial=f"q-{r}-{v}", task="q", repeat=r, variant=v)
            for r in range(3)
            for v in ("B", "T")
        ],
    }
    report = describe(plan, tmp_path, [["T", "B"]])
    assert report["planned"] == 6
    effect = report["paired_descriptive_effects"][0]
    assert effect["accuracy_difference_bounds"] == [-1, 1]
    assert effect["resource_ratio"] is None


def test_controlled_manipulation_is_context_only():
    from playbook.experiments.b_controlled import policy, workflow
    from playbook.experiments.core import load_tasks

    root = Path(__file__).resolve().parents[1]
    for task in load_tasks(root / "datasets/m6/delegation-formal.json"):
        full, lean = policy(task, "D2"), policy(task, "D3")
        assert full["instruction_prefix"] == lean["instruction_prefix"]
        assert full["allowed_paths"] == lean["allowed_paths"]
        assert set(lean["forced_context_paths"]) < set(full["forced_context_paths"])
        assert policy(task, "D3") == policy(task, "D4")
        assert workflow(task, "D2") == workflow(task, "D3") == workflow(task, "D4")


def test_launch_rejects_unreviewed_manifest(tmp_path):
    import json

    import pytest

    from playbook.experiments.formal_run import launch

    (tmp_path / "manifest.json").write_text("{}")
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"approved_fixed_task_execution": True}))
    with pytest.raises(ValueError, match="review"):
        launch(tmp_path, "A", review, tmp_path / "missing-proof.json")
