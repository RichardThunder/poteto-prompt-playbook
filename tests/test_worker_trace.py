import hashlib
import json
from pathlib import Path

import pytest

from playbook.config import Settings
from playbook.eval.models import TrialExecution, TrialUsage
from playbook.eval.runners import TrialInterrupted
from playbook.eval.workers import ReadOnlyWorker, SharedBudget
from playbook.exceptions import BudgetExceededError


@pytest.mark.parametrize("mode", ["success", "interrupted", "exception", "large"])
def test_worker_trace_saved_on_all_runner_outcomes(tmp_path: Path, monkeypatch, mode: str) -> None:
    settings = Settings(
        openai_model="test", model_token_prices={"test": (1, 1, 1)}, m6_unlimited_budget=True
    )
    budget = SharedBudget(settings, "test")
    budget.reserve("parent", "task", 100, None)
    (tmp_path / "input").write_text("visible")

    def runner(*args, **kwargs):
        execution = TrialExecution(
            usage=TrialUsage(input_tokens=20),
            final_output=json.dumps(
                {
                    "conclusion": "x" * (1100000 if mode == "large" else 1),
                    "evidence_paths": ["input"],
                    "checks": [],
                    "unresolved": [],
                }
            ),
        )
        if mode == "interrupted":
            raise TrialInterrupted(BudgetExceededError("stopped"), execution)
        if mode == "exception":
            raise ValueError("failure")
        return execution

    monkeypatch.setattr("playbook.eval.workers.run_codex_stream", runner)
    receipt = ReadOnlyWorker(settings, budget, tmp_path / "receipts").run(
        "task", "parent", tmp_path, ["input"], "Analyze", tokens=100
    )
    assert receipt.trace_artifact is not None
    raw = (tmp_path / "receipts" / receipt.trace_artifact).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == receipt.trace_sha256
    assert len(raw) <= 1048576
    trace = json.loads(raw)
    assert trace["unknown"] == (mode in {"interrupted", "exception"})
    if mode == "large":
        assert trace["truncated"]
    if mode == "exception":
        assert trace["execution"] is None
