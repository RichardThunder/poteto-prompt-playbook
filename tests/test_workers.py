"""Offline safety checks for the separate M6 account and worker contract."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from playbook.config import Settings
from playbook.eval.models import TrialUsage
from playbook.eval.workers import SharedBudget
from playbook.exceptions import BudgetExceededError


def account() -> SharedBudget:
    return SharedBudget(
        Settings(
            model_token_prices={"test": (2, 0.1, 10)},
            max_run_tokens=1000,
            max_tokens_per_task=500,
            max_eval_usd=1,
        ),
        "test",
    )


def test_atomic_concurrent_reservations() -> None:
    budget = account()
    budget.reserve("parent", "task", 100, None)

    def reserve(identity: str) -> bool:
        try:
            budget.reserve(identity, "task", 100, "parent")
        except BudgetExceededError:
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(reserve, map(str, range(8)))) == 2
    assert len(budget.active) == 3


def test_unknown_usage_retains_reservation_and_stops_account() -> None:
    budget = account()
    budget.reserve("parent", "task", 100, None)
    budget.settle("parent", None)
    assert budget.charges["parent"][1] == 100
    with pytest.raises(BudgetExceededError):
        budget.reserve("next", "other", 1, None)


def test_depth_count_and_shared_task_limit() -> None:
    budget = account()
    budget.reserve("parent", "task", 100, None)
    with pytest.raises(BudgetExceededError):
        budget.reserve("large", "task", 401, "parent")
    budget.reserve("child", "task", 100, "parent")
    with pytest.raises(BudgetExceededError):
        budget.reserve("grandchild", "task", 1, "child")
    budget.settle("child", TrialUsage(input_tokens=20))
    budget.reserve("second", "task", 100, "parent")
    budget.settle("second", TrialUsage(input_tokens=20))
    with pytest.raises(BudgetExceededError):
        budget.reserve("third", "task", 1, "parent")


def test_worker_independent_usage_and_evidence(tmp_path, monkeypatch) -> None:
    from playbook.eval.models import TrialExecution
    from playbook.eval.workers import ReadOnlyWorker, WorkerReceipt

    budget = account()
    settings = budget.settings.model_copy(update={"openai_model": "test"})
    budget.reserve("parent", "task", 100, None)
    root = tmp_path / "root"
    root.mkdir()
    (root / "input.txt").write_text("sample")
    observed = []

    def stream(settings, directory, prompt, model, **kwargs):
        assert directory != root
        assert str(root) not in prompt
        assert kwargs["read_only"] and kwargs["isolated_environment"]
        observed.append(prompt)
        return TrialExecution(
            final_output='{"conclusion":"sample","evidence_paths":["input.txt"],'
            '"checks":[],"unresolved":[]}',
            usage=TrialUsage(input_tokens=20, output_tokens=10),
        )

    monkeypatch.setattr("playbook.eval.workers.run_codex_stream", stream)
    worker = ReadOnlyWorker(settings, budget, tmp_path / "receipts")
    receipt = worker.run("task", "parent", root, ["input.txt"], "Analyze", tokens=100)
    assert receipt.status == "success"
    assert receipt.usage is not None
    assert receipt.usage.total == 30
    assert budget.charges[receipt.process_id][1] == 30
    saved = WorkerReceipt.model_validate_json(
        (tmp_path / "receipts" / f"{receipt.process_id}.json").read_text()
    )
    assert saved == receipt
    assert len(observed) == 1


def test_worker_rejects_symlink_before_model_launch(tmp_path) -> None:
    from playbook.eval.workers import ReadOnlyWorker

    budget = account()
    root = tmp_path / "root"
    root.mkdir()
    (root / "escape").symlink_to(tmp_path / "secret")
    worker = ReadOnlyWorker(
        budget.settings.model_copy(update={"openai_model": "test"}),
        budget,
        tmp_path / "receipts",
    )
    receipt = worker.run("task", "parent", root, ["escape"], "Analyze", tokens=100)
    assert receipt.status == "input_error"
    assert (tmp_path / "receipts" / f"{receipt.process_id}.json").exists()
    assert not budget.charges


def test_settlement_cannot_replace_previous_charge() -> None:
    budget = account()
    budget.reserve("p", "t", 100, None)
    budget.settle("p", TrialUsage(input_tokens=30))
    with pytest.raises(BudgetExceededError):
        budget.settle("p", TrialUsage())
    assert budget.charges["p"][1] == 30


def test_persistent_unknown_usage_survives_restart(tmp_path) -> None:
    settings = account().settings
    ledger = tmp_path / "budget.json"
    first = SharedBudget(settings, "test", ledger)
    first.reserve("p", "t", 100, None)
    second = SharedBudget(settings, "test", ledger)
    second.observe("p", TrialUsage(input_tokens=20))
    second.settle("p", TrialUsage(input_tokens=20), complete=False)
    recovered = SharedBudget(settings, "test", ledger)
    assert recovered.charges["p"][1] == 100
    assert recovered.observed["p"].total == 20
    assert recovered.halted
    with pytest.raises(BudgetExceededError):
        recovered.reserve("new", "t", 10, None)


def test_multiple_accounts_share_atomic_reservations(tmp_path) -> None:
    settings = account().settings
    ledger = tmp_path / "budget.json"
    first = SharedBudget(settings, "test", ledger)
    second = SharedBudget(settings, "test", ledger)
    first.reserve("p", "t", 100, None)
    second.reserve("c", "t", 100, "p")
    first.reserve("d", "t", 100, "p")
    with pytest.raises(BudgetExceededError):
        first.reserve("e", "t", 100, "p")


def test_interrupted_worker_keeps_measured_usage_and_unknown_allowance(tmp_path, monkeypatch):
    from playbook.eval.models import TrialExecution
    from playbook.eval.runners import TrialInterrupted
    from playbook.eval.workers import ReadOnlyWorker

    budget = account()
    budget.reserve("parent", "task", 100, None)
    root = tmp_path / "root"
    root.mkdir()
    (root / "x").write_text("x")

    def interrupted(*args, **kwargs):
        kwargs["observe_usage"](TrialUsage(input_tokens=20))
        raise TrialInterrupted(
            BudgetExceededError("interrupted"),
            TrialExecution(usage=TrialUsage(input_tokens=20)),
        )

    monkeypatch.setattr("playbook.eval.workers.run_codex_stream", interrupted)
    worker = ReadOnlyWorker(
        budget.settings.model_copy(update={"openai_model": "test"}), budget, tmp_path / "receipts"
    )
    receipt = worker.run("task", "parent", root, ["x"], "Analyze", tokens=100)
    assert receipt.usage is not None
    assert receipt.usage.total == 20
    assert budget.observed[receipt.process_id].total == 20
    assert budget.charges[receipt.process_id][1] == 100
    assert budget.halted


def test_receipt_save_failure_after_reserve_halts_account(tmp_path, monkeypatch):
    from pathlib import Path

    from playbook.eval.workers import ReadOnlyWorker

    budget = account()
    budget.reserve("parent", "task", 100, None)
    root = tmp_path / "root"
    root.mkdir()
    (root / "x").write_text("x")
    worker = ReadOnlyWorker(
        budget.settings.model_copy(update={"openai_model": "test"}), budget, tmp_path / "receipts"
    )
    original = Path.write_text
    count = 0

    def failing_write(path, *args, **kwargs):
        nonlocal count
        if path.suffix == ".tmp":
            count += 1
            if count == 2:
                raise OSError("disk full")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", failing_write)
    receipt = worker.run("task", "parent", root, ["x"], "Analyze", tokens=100)
    assert receipt.status == "task_failure"
    assert budget.halted
    assert budget.active == {"parent"}
    assert budget.charges[receipt.process_id][1] == 100


def test_worker_mcp_exposes_real_worker_schema():
    from playbook.eval.worker_mcp import _dispatch

    tool = _dispatch("tools/list")["tools"][0]
    assert tool["name"] == "analyze_files"
    assert tool["inputSchema"]["additionalProperties"] is False


def test_unlimited_mode_keeps_usage_and_child_count_limits():
    settings = account().settings.model_copy(update={"m6_unlimited_budget": True})
    budget = SharedBudget(settings, "test")
    budget.reserve("p", "t", 1000000, None)
    budget.reserve("c", "t", 1000000, "p")
    budget.reserve("second", "t", 1, "p")
    with pytest.raises(BudgetExceededError):
        budget.reserve("third", "t", 1, "p")
    budget.observe("c", TrialUsage(input_tokens=2000000))
    budget.settle("c", TrialUsage(input_tokens=2000000))
    assert budget.charges["c"][1] == 2000000
    assert not budget.halted


def test_cancel_independent_child_process_group(tmp_path):
    # Cancellation of arbitrary externally registered PIDs is deliberately refused.
    budget = account()
    budget.reserve("p", "t", 100, None)
    budget.reserve("c", "t", 100, "p")
    budget.process_event("c", "p", "started", 12345)
    budget.cancel_children("p")
    assert budget.halted


def test_recycled_pid_is_never_signalled(monkeypatch):
    budget = account()
    budget.reserve("p", "t", 100, None)
    budget.reserve("c", "t", 100, "p")
    monkeypatch.setattr("playbook.eval.workers._process_identity", lambda pid: "original")
    budget.process_event("c", "p", "started", 12345)
    monkeypatch.setattr("playbook.eval.workers._process_identity", lambda pid: "replacement")

    def forbidden(*args):
        pytest.fail("Recycled PID must not be killed")

    monkeypatch.setattr("os.killpg", forbidden)
    budget.cancel_children("p")
    assert budget.halted
    assert budget.charges["c"][1] == 100


def test_worker_total_input_limit(tmp_path):
    from playbook.eval.workers import ReadOnlyWorker

    budget = account()
    root = tmp_path / "root"
    root.mkdir()
    (root / "a").write_bytes(b"x" * 700000)
    (root / "b").write_bytes(b"x" * 700000)
    worker = ReadOnlyWorker(
        budget.settings.model_copy(update={"openai_model": "test"}), budget, tmp_path / "receipts"
    )
    receipt = worker.run("t", "p", root, ["a", "b"], "Analyze", tokens=100)
    assert receipt.status == "input_error"
    assert not budget.charges
    assert str(root) not in (receipt.error or "")


@pytest.mark.parametrize("paths,instruction", [(["x"] * 33, "a"), ([], "x" * 65537)])
def test_oversized_request_has_receipt(tmp_path, paths, instruction):
    from playbook.eval.workers import ReadOnlyWorker

    budget = account()
    worker = ReadOnlyWorker(
        budget.settings.model_copy(update={"openai_model": "test"}), budget, tmp_path / "receipts"
    )
    receipt = worker.run("t", "p", tmp_path, paths, instruction, tokens=100)
    assert receipt.status == "input_error"
    assert (tmp_path / "receipts" / f"{receipt.process_id}.json").exists()
