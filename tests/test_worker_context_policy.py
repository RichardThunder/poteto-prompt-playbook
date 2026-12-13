from pathlib import Path

import pytest

from playbook.eval.worker_mcp import ContextPolicy, WorkerRequest
from playbook.exceptions import SandboxViolationError


def test_context_manipulation_preserves_authorization(tmp_path: Path) -> None:
    (tmp_path / "a").write_text("relevant")
    (tmp_path / "b").write_text("background")
    request = WorkerRequest(paths=["a"], instruction="Analyze")
    full = ContextPolicy(
        instruction_prefix="Visible task", allowed_paths=["a", "b"], forced_context_paths=["a", "b"]
    )
    narrow = full.model_copy(update={"forced_context_paths": ["a"]})
    assert full.allowed_paths == narrow.allowed_paths
    assert full.prepare(request, tmp_path)[0] == ["a", "b"]
    assert narrow.prepare(WorkerRequest(paths=["b"], instruction="Analyze"), tmp_path)[0] == ["a"]
    assert "Visible task" in full.prepare(request, tmp_path)[1]


@pytest.mark.parametrize("name", ["../a", "./a", "x/../a", "/a", "a//b", "missing"])
def test_reject_alias_and_escape(tmp_path: Path, name: str) -> None:
    policy = ContextPolicy(instruction_prefix="", allowed_paths=["a"], forced_context_paths=["a"])
    with pytest.raises((ValueError, OSError)):
        policy.prepare(WorkerRequest(paths=[name], instruction=""), tmp_path)


def test_symlink_rejected(tmp_path: Path) -> None:
    (tmp_path / "a").symlink_to("/etc/passwd")
    policy = ContextPolicy(instruction_prefix="", allowed_paths=["a"], forced_context_paths=["a"])
    with pytest.raises((OSError, ValueError, SandboxViolationError)):
        policy.prepare(WorkerRequest(paths=["a"], instruction=""), tmp_path)


def test_mcp_legacy_and_policy_evidence(tmp_path: Path, monkeypatch) -> None:
    import json
    from types import SimpleNamespace

    from playbook.eval import worker_mcp

    (tmp_path / "a").write_text("visible")
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    captured = []

    class Stub:
        def __init__(self, *args):
            pass

        def run(self, task, parent, root, paths, instruction, **kwargs):
            captured.append((paths, instruction))
            assert (root / "a").read_text() == "visible"
            return SimpleNamespace(
                status="success",
                input_sha256="input-hash",
                process_id="p",
                model_dump_json=lambda **kwargs: "{}",
            )

    monkeypatch.setattr(worker_mcp, "ReadOnlyWorker", Stub)
    monkeypatch.setattr(worker_mcp, "SharedBudget", lambda *args: None)
    config = dict(
        settings={},
        root=str(tmp_path),
        ledger=str(tmp_path / "ledger"),
        receipts=str(receipts),
        task_id="t",
        parent_id="p",
        worker_tokens=100,
    )
    request = dict(name="analyze_files", arguments=dict(paths=["a"], instruction="visible"))
    assert not worker_mcp._call(request, config)["isError"]
    assert captured == [(["a"], "visible")]
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "a").write_text("visible")
    from playbook.experiments.core import digest

    config["input_snapshot"] = {"root": str(snapshot), "sha256": digest({"a": "visible"})}
    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / "a").write_text("tampered by coordinator")
    config["root"] = str(parent)
    config["context_policy"] = dict(
        instruction_prefix="Task", allowed_paths=["a"], forced_context_paths=["a"]
    )
    assert not worker_mcp._call(request, config)["isError"]
    evidence = json.loads((receipts / "p.context.json").read_text())
    assert evidence["actual_paths"] == ["a"]
    assert evidence["input_sha256"] == "input-hash"
    assert len(evidence["policy_sha256"]) == 64
    assert captured[-1] == (["a"], "Task")
    assert evidence["snapshot_sha256"] == config["input_snapshot"]["sha256"]
    (snapshot / "a").write_text("changed snapshot")
    assert worker_mcp._call(request, config)["isError"]
    assert len(captured) == 2
    assert list(receipts.glob("*.rejection.json"))
