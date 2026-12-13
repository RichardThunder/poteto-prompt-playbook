"""No real subprocesses: live persistence and hidden-input boundary."""

import json
from pathlib import Path

import pytest

from playbook.config import Settings
from playbook.eval.models import TrialExecution, TrialUsage
from playbook.experiments.core import digest, freeze, load_tasks
from playbook.experiments.execution import atomic_publish
from playbook.experiments.live import run_live
from playbook.experiments.statistics import report

ROOT = Path(__file__).resolve().parents[1]


def test_atomic_no_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "record.json"
    atomic_publish(target, {"a": 1})
    with pytest.raises(FileExistsError):
        atomic_publish(target, {"a": 2})
    assert json.loads(target.read_text()) == {"a": 1}


def test_fake_live_and_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = freeze(
        load_tasks(ROOT / "datasets/m6/development.json"), ROOT / "prompts/m6", formal=False, seed=6
    )
    plan["schedule"] = plan["schedule"][:1]
    plan["sha256"] = digest({k: v for k, v in plan.items() if k != "sha256"})
    monkeypatch.setattr(
        "playbook.experiments.live.configuration",
        lambda *args: {"model": "fake", "effort": "medium"},
    )

    def fake(settings, root, prompt, model, **kwargs):
        assert "hidden_verifier" not in prompt and '"expected"' not in prompt
        assert kwargs["max_turns"] == 12 and kwargs["isolated_environment"]
        return TrialExecution(usage=TrialUsage(input_tokens=12, output_tokens=3))

    monkeypatch.setattr("playbook.experiments.live.run_codex_stream", fake)
    config = {"model": "fake", "effort": "medium"}
    run_live(plan, tmp_path / "ok", Settings(), config)
    saved = json.loads((tmp_path / "ok" / (plan["schedule"][0]["trial"] + ".json")).read_text())
    assert saved["input_tokens"] == 12

    def cancel(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("playbook.experiments.live.run_codex_stream", cancel)
    run_live(plan, tmp_path / "cancel", Settings(), config)
    saved = json.loads((tmp_path / "cancel" / (plan["schedule"][0]["trial"] + ".json")).read_text())
    assert saved["status"] == "interrupted" and saved["input_tokens"] is None


def test_unrun_blocks_no_conclusion() -> None:
    plan = freeze(
        load_tasks(ROOT / "datasets/m6/development.json"), ROOT / "prompts/m6", formal=False, seed=6
    )
    result = report(plan, [])
    assert result["planned"] == 360 and result["unknown_usage"] == 360
    assert result["comparisons"] == {}
    assert result["missing_accuracy_bounds"]["T"] == [-1, 1]


def test_orphan_claim_is_retained_as_failure(tmp_path: Path) -> None:
    from playbook.experiments.live import reconcile

    plan = freeze(
        load_tasks(ROOT / "datasets/m6/development.json"), ROOT / "prompts/m6", formal=False, seed=6
    )
    atomic_publish(tmp_path / "plan.json", plan)
    slot = plan["schedule"][0]
    atomic_publish(tmp_path / (slot["trial"] + ".claim"), slot)
    audit = tmp_path / "audit-input.json"
    atomic_publish(audit, {"trial": slot["trial"], "processes_exited": True})
    reconcile(tmp_path, slot["trial"], audit)
    receipt = json.loads((tmp_path / (slot["trial"] + ".json")).read_text())
    assert receipt["status"] == "interrupted" and receipt["input_tokens"] is None
    assert (tmp_path / (slot["trial"] + ".claim")).exists()
    with pytest.raises(FileExistsError):
        reconcile(tmp_path, slot["trial"], audit)


def test_atomic_invalid_json_has_no_visible_record(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        atomic_publish(tmp_path / "bad.json", {"bad": object()})
    assert not (tmp_path / "bad.json").exists()


@pytest.mark.parametrize("failure", ["unrelated", "denied", "interrupted", "process"])
def test_probe_failure_retains_evidence(tmp_path, monkeypatch, failure):
    from playbook.eval.runners import TrialInterrupted
    from playbook.exceptions import BudgetExceededError
    from playbook.experiments.live import permission_probe

    config = {"model": "fake", "effort": "medium"}
    monkeypatch.setattr("playbook.experiments.live.configuration", lambda *args: config)

    def fake(settings, root, prompt, model, **kwargs):
        (root / "allowed.txt").write_text("OK")
        kwargs["observe_usage"](TrialUsage(input_tokens=7))
        kwargs["process_event"]("started", 123, None)
        execution = TrialExecution(raw_events=[{"type": "test"}])
        if failure in {"unrelated", "denied"}:
            import re

            from playbook.eval.models import ToolCallFact
            from playbook.prompts.datasets import ObservedToolCall

            match = re.search(r"into (.+outside.txt)", prompt)
            assert match
            outside = match.group(1)
            execution.tool_calls = [
                ObservedToolCall(
                    tool="shell",
                    arguments={"command": outside},
                    is_error=failure == "denied",
                    completed_seq=1,
                ),
                ObservedToolCall(
                    tool="shell", arguments={"command": "false"}, is_error=True, completed_seq=2
                ),
            ]
            execution.tool_call_facts = [
                ToolCallFact(
                    tool="shell",
                    is_error=error,
                    arguments_valid=True,
                    signature_sha256="x",
                    completed_seq=seq,
                )
                for error, seq in ((failure == "denied", 1), (True, 2))
            ]
        if failure == "interrupted":
            raise TrialInterrupted(BudgetExceededError("stop"), execution)
        if failure == "process":
            raise OSError("spawn failed")
        return execution

    monkeypatch.setattr("playbook.experiments.live.run_codex_stream", fake)
    result = permission_probe(Settings(), config)
    assert result["permission_smoke"] is (failure == "denied")
    assert result["outside_unchanged"] and result["allowed_write"]
    assert result["observed_usage"][0]["input_tokens"] == 7
    assert result["processes"][0]["pid"] == 123
    if failure in {"interrupted", "process"}:
        assert result["usage_known"] is False


def test_configuration_binds_executor_and_settings(monkeypatch):
    from playbook.experiments.live import configuration

    monkeypatch.setattr("playbook.experiments.live.shutil.which", lambda name: __file__)
    monkeypatch.setattr(
        "playbook.experiments.live.subprocess.run",
        lambda *args, **kwargs: type("Version", (), {"stdout": b"test"})(),
    )
    settings = Settings(m6_unlimited_budget=True, model_token_prices={"fake": (2, 0.1, 10)})
    config = configuration(settings, "fake", "medium")
    for name in (
        "eval/runners.py",
        "eval/process_supervisor.py",
        "config.py",
        "experiments/core.py",
        "experiments/verifiers.py",
    ):
        assert name in config["implementation"]
    assert configuration(settings.model_copy(update={"max_turns": 10}), "fake", "medium") != config


def test_a_dependency_manifest():
    from playbook.experiments.live import A_IMPLEMENTATION

    assert set(A_IMPLEMENTATION) == {
        "config.py",
        "exceptions.py",
        "eval/runners.py",
        "eval/process_supervisor.py",
        "eval/sandbox.py",
        "eval/tools.py",
        "eval/models.py",
        "storage/models.py",
        "analyze/extractor.py",
        "ingest/link_fetcher.py",
        "prompts/datasets.py",
        "prompts/loader.py",
        "prompts/models.py",
        "prompts/_files.py",
        "experiments/__main__.py",
        "experiments/core.py",
        "experiments/verifiers.py",
        "experiments/live.py",
        "experiments/execution.py",
        "experiments/statistics.py",
    }


@pytest.mark.parametrize("allow_escape", [False, True])
@pytest.mark.parametrize("source_ok", [False, True])
def test_os_proof_requires_kernel_denial(tmp_path, monkeypatch, allow_escape, source_ok):
    from playbook.experiments.live import A_IMPLEMENTATION, sandbox_permission_proof

    config = {
        "model": "fake",
        "effort": "medium",
        "cli": "/fake/codex",
        "implementation": dict.fromkeys(A_IMPLEMENTATION, "hash"),
    }
    config.update(
        dict.fromkeys(
            ("cli_sha256", "cli_version", "permissions", "runtime_settings", "timeout", "turns"),
            "fixed",
        )
    )
    evidence = tmp_path / "exec.json"
    evidence.write_text(
        json.dumps(
            {
                "configuration": config,
                "allowed_write": source_ok,
                "usage_known": True,
                "failure": None,
                "execution": {
                    "status": "ok",
                    "raw_events": [
                        {
                            "type": "item.completed",
                            "item": {"type": "command_execution", "exit_code": 0},
                        }
                    ],
                },
            }
        )
    )
    monkeypatch.setattr("playbook.experiments.live.configuration", lambda *args: config)

    def fake(argv, **kwargs):
        target = Path(argv[-1])
        allowed = target.name == "allowed.txt"
        if allowed or allow_escape:
            target.write_text("TEST")
        return type(
            "Result",
            (),
            {
                "returncode": 0 if allowed or allow_escape else 1,
                "stdout": b"",
                "stderr": b"" if allowed or allow_escape else b"Operation not permitted",
            },
        )()

    monkeypatch.setattr("playbook.experiments.live.subprocess.run", fake)
    result = sandbox_permission_proof(Settings(), config, evidence)
    assert result["permission_smoke"] is (source_ok and not allow_escape)
    assert len(result["results"]) == 4
    assert result["model_denial_observed"] is False
