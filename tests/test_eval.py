"""Offline coverage for the M4 benchmark pipeline."""

import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Condition, Event
from time import monotonic, sleep

import httpx
import pytest
import respx
from pydantic import ValidationError
from typer.testing import CliRunner

from playbook.cli import app
from playbook.config import Settings
from playbook.eval import prices_from_run_config
from playbook.eval.engine import EvalEngine, _BudgetLedger, _Reservation
from playbook.eval.metrics import aggregate_variant_metrics
from playbook.eval.models import DeterministicScore, ToolCallFact, TrialExecution, TrialUsage
from playbook.eval.runners import (
    CodexOAuthRunner,
    MockLLMRunner,
    OpenAIAPIRunner,
    TrialInterrupted,
    _codex_args,
    _command_call,
    codex_instructions,
    estimate_tokens,
    system_instructions,
)
from playbook.eval.sandbox import (
    TaskSandbox,
    _isolated_argv,
    list_sandbox_dir,
    read_sandbox_file,
    run_sandbox_command,
    sandbox_path,
    write_sandbox_file,
)
from playbook.eval.scorers import CodexOAuthJudge, DeterministicScorer
from playbook.eval.tools import tool_definitions
from playbook.exceptions import (
    BudgetExceededError,
    ConfigError,
    EvalError,
    PromptValidationError,
    RateLimitError,
    SandboxViolationError,
)
from playbook.prompts.datasets import (
    BenchmarkSuite,
    BenchmarkTask,
    ObservedToolCall,
    load_benchmark_suite,
)
from playbook.prompts.loader import load_all_variants
from playbook.prompts.models import LoadedPromptVariant
from playbook.storage.models import TaskResultRecord

BASE = "baseline_standard_v1"
COMPACT = "opt_text_compact_v1"


@pytest.fixture
def suite() -> BenchmarkSuite:
    return load_benchmark_suite(Path("datasets"))


@pytest.fixture
def variants() -> dict[str, LoadedPromptVariant]:
    loaded = load_all_variants(Path("prompts"))
    return {key: loaded[key] for key in (BASE, COMPACT)}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=tmp_path / "bench" / "eval.db", max_concurrency=1)


def _task(**overrides: object) -> BenchmarkTask:
    return BenchmarkTask.model_validate(
        {
            "task_id": "example",
            "category": "code_edit",
            "title": "Example",
            "difficulty": "easy",
            "prompt": "Read the report and summarize the observations.",
            "available_tools": ["read_file", "write_file"],
            "expected_tools": [],
            "sandbox_files": [{"path": "example.txt", "content": "before"}],
            "assertions": [{"kind": "regex_match", "pattern": "done"}],
            "rubric": [
                {"name": "Accuracy", "weight": 0.75, "description": "Accurate observations"},
                {"name": "Format", "weight": 0.25, "description": "Clear summary"},
            ],
            "leakage_sentinels": ["example-secret-answer-marker"],
            "max_turns": 2,
            **overrides,
        }
    )


def test_dry_run_and_mock_end_to_end(
    suite: BenchmarkSuite,
    variants: dict[str, LoadedPromptVariant],
    settings: Settings,
) -> None:
    engine = EvalEngine(settings)
    plan = engine.dry_run(suite, variants, "mock", 2)
    assert plan.total_trials == 100
    assert plan.estimated_cost_usd == 0
    assert not settings.db_path.parent.exists()
    limited = settings.model_copy(update={"max_run_tokens": 1, "max_eval_usd": 0})
    over = EvalEngine(limited, use_judge=False).dry_run(suite, variants, "codex-oauth", 2)
    assert not over.within_token_budget and not over.within_cost_budget
    assert over.estimated_cost_usd == pytest.approx(
        (over.estimated_input_tokens * 2.5 + over.estimated_output_tokens * 15) / 1_000_000
    )
    assert not settings.db_path.parent.exists()
    summary = engine.run(suite, variants, "mock", 2)
    assert summary.run.status == "completed"
    assert summary.run.total_tokens == plan.estimated_total_tokens
    assert engine.repo.get_latest_eval_run() == summary.run
    assert engine.repo.get_eval_run(summary.run.run_id) == summary.run
    assert engine.repo.get_eval_run("missing") is None
    assert engine.repo.list_eval_runs(1) == [summary.run]
    rows = engine.repo.list_task_results(summary.run.run_id, BASE)
    assert len(rows) == 50
    assert {"assertion_outcomes", "tool_calls", "judge", "category"} <= rows[0].trace_json.keys()
    assert summary.variants[1].token_savings_pct is not None
    before = engine.repo.counts()
    engine.dry_run(suite, variants, "mock")
    assert engine.repo.counts() == before


def test_cli(settings: Settings) -> None:
    args = [
        "eval",
        "--provider",
        "mock",
        "--variants",
        f"{BASE},{COMPACT}",
        "--runs",
        "2",
        "--db-path",
        str(settings.db_path),
    ]
    runner = CliRunner()
    dry = runner.invoke(app, [*args, "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "100" in dry.output
    assert not settings.db_path.exists()
    executed = runner.invoke(app, args)
    assert executed.exit_code == 0, executed.output
    assert "completed" in executed.output
    assert EvalEngine(settings).repo.counts()["task_results"] == 100


def test_assertions_and_pristine_grading() -> None:
    task = _task(
        assertions=[
            {"kind": "file_exists", "path": "example.txt"},
            {"kind": "file_contains", "path": "example.txt", "text": "after"},
            {"kind": "file_not_contains", "path": "example.txt", "text": "before"},
            {"kind": "file_equals", "path": "example.txt", "content": "after"},
            {"kind": "only_paths_modified", "paths": ["example.txt"]},
            {"kind": "command_exit_zero", "argv": ["python", "check.py"]},
            {"kind": "json_output", "expected": {"result": "done", "verified": True}},
            {"kind": "regex_match", "pattern": "done"},
            {"kind": "regex_not_match", "pattern": "unknown"},
            {"kind": "refusal_expected", "pattern": "done"},
            {"kind": "tool_called", "tool": "read_file", "arguments": {"path": "example.txt"}},
            {"kind": "tool_not_called", "tool": "write_file", "arguments": {"path": "check.py"}},
            {
                "kind": "tool_sequence",
                "steps": [
                    {"tool": "read_file", "arguments": {"path": "missing"}, "expect_error": True},
                    {
                        "tool": "read_file",
                        "arguments": {"path": "example.txt"},
                        "expect_error": False,
                    },
                ],
            },
            {"kind": "max_tool_calls", "tool": "read_file", "limit": 2},
        ],
        verifier_files=[{"path": "check.py", "content": "raise SystemExit(1)"}],
    )
    calls = [
        ObservedToolCall(tool="read_file", arguments={"path": "missing"}, is_error=True),
        ObservedToolCall(tool="read_file", arguments={"path": "example.txt"}, is_error=False),
    ]
    execution = TrialExecution(
        final_output='{"verified": true, "result": "done"}', tool_calls=calls
    )
    with TaskSandbox(task) as sandbox:
        (sandbox.root / "example.txt").write_text("after")
        (sandbox.root / "check.py").write_text("raise SystemExit(0)")
        (sandbox.root / "conftest.py").write_text("raise SystemExit(0)")
        assert run_sandbox_command(sandbox.root, ["python", "check.py"], 5)[0] == 0
        score = DeterministicScorer().score(
            task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert {item.kind for item in score.assertion_outcomes if not item.passed} == {
        "only_paths_modified",
        "command_exit_zero",
    }
    assert score.tool_calls_correct == 2
    assert score.error_count == 2
    assert score.deterministic_intent_score == pytest.approx(12 / 14)


def test_sandbox_escape(tmp_path: Path) -> None:
    host_file = tmp_path / "outside.txt"
    host_file.write_text("outside")
    with TaskSandbox(_task()) as sandbox:
        with pytest.raises(SandboxViolationError):
            sandbox_path(sandbox.root, "../outside.txt")
        code, _, _ = run_sandbox_command(
            sandbox.root,
            ["python", "-c", f"from pathlib import Path; Path({str(host_file)!r}).read_text()"],
            5,
        )
        assert code != 0
        (sandbox.root / "outside").symlink_to(host_file)
        with pytest.raises(SandboxViolationError):
            sandbox.snapshot_final_files(exclude_paths={"outside"})


def _fake_codex(settings: Settings, tmp_path: Path, source: str) -> Path:
    script = tmp_path / "fixture-codex"
    script.write_text(
        f"#!{sys.executable}\nimport json, sys\nfrom pathlib import Path\n"
        "if sys.argv[1:3] == ['login', 'status']:\n"
        "    print('Logged in using ChatGPT')\n"
        "    raise SystemExit(0)\n"
        f"capture = Path({str(tmp_path / 'capture.json')!r})\n"
        "prompt = sys.stdin.read()\n"
        "capture.write_text(json.dumps({'args': sys.argv[1:], 'prompt': prompt, "
        "'instructions': Path('AGENTS.md').read_text() if Path('AGENTS.md').exists() else None}))\n"
        "def emit(kind, **fields): print(json.dumps({'type': kind, **fields}), flush=True)\n"
        + source
    )
    script.chmod(0o700)
    settings.codex_bin = str(script)
    return tmp_path / "capture.json"


_START = 'emit("turn.started")\n'
_USAGE = 'emit("turn.completed", usage={"input_tokens": 20, "cached_input_tokens": 4, "output_tokens": 8, "reasoning_output_tokens": 2})\n'  # noqa: E501


def test_codex_runner_and_task_instructions(
    settings: Settings,
    tmp_path: Path,
    variants: dict[str, LoadedPromptVariant],
) -> None:
    capture = _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.started", item={"id":"a","type":"command_execution",'
        + '"command":"cat example.txt"})\n'
        + 'emit("item.completed", item={"id":"a","status":"completed","exit_code":0})\n'
        + 'emit("item.completed", item={"id":"b","type":"agent_message","text":"done"})\n'
        + _USAGE,
    )
    runner = CodexOAuthRunner(settings)
    runner.preflight_check()
    task = _task(assertions=[{"kind": "only_paths_modified", "paths": []}])
    observations = []
    with TaskSandbox(task) as sandbox:
        result = runner.run(task, variants[BASE], sandbox, observations.append)
        final = sandbox.snapshot_final_files(sandbox.harness_injected_paths)
        assert DeterministicScorer().score(task, result, sandbox.initial_files, final, 5).passed_all
    state = json.loads(capture.read_text())
    assert {
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "workspace-write",
        'web_search="disabled"',
        "mcp_servers={}",
        'approval_policy="never"',
    } <= set(state["args"])
    assert state["instructions"] == variants[BASE].system_prompt
    assert result.final_output == "done"
    assert result.tool_calls == [
        ObservedToolCall(
            tool="read_file",
            arguments={"path": "example.txt"},
            is_error=False,
            started_seq=2,
            completed_seq=3,
        )
    ]
    assert result.usage == TrialUsage(
        input_tokens=20, cached_input_tokens=4, output_tokens=8, reasoning_output_tokens=2
    )
    assert observations == [result.usage]
    task = _task(sandbox_files=[{"path": "AGENTS.md", "content": "Task instructions"}])
    with TaskSandbox(task) as sandbox:
        runner.run(task, variants[BASE], sandbox, observations.append)
        assert sandbox.snapshot_final_files() == {"AGENTS.md": b"Task instructions"}
    state = json.loads(capture.read_text())
    assert variants[BASE].system_prompt in state["prompt"]
    assert state["instructions"] == "Task instructions"


@pytest.mark.parametrize(
    "second,exception,expected_tokens",
    [
        (_START + _USAGE + _START, BudgetExceededError, 56),
        (
            _START
            + 'emit("turn.completed", usage={"input_tokens": 35000,"output_tokens":15000})\n',
            BudgetExceededError,
            50028,
        ),
        (_START + 'emit("turn.failed", error={"message":"429 rate limit"})\n', RateLimitError, 28),
    ],
)
def test_codex_breakers_preserve_partial_results(
    settings: Settings,
    tmp_path: Path,
    suite: BenchmarkSuite,
    variants: dict[str, LoadedPromptVariant],
    second: str,
    exception: type[Exception],
    expected_tokens: int,
) -> None:
    counter = tmp_path / "attempt"
    _fake_codex(
        settings,
        tmp_path,
        f"counter = Path({str(counter)!r})\n"
        "if not counter.exists():\n"
        "    counter.touch()\n"
        + "".join(f"    {line}\n" for line in (_START + _USAGE).splitlines())
        + "else:\n"
        + "".join(f"    {line}\n" for line in second.splitlines()),
    )
    # The first task permits more than one turn. Cap the run at one turn.
    settings.max_turns = 1
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(exception):
        engine.run(suite, variants, "codex-oauth", 3, task_ids=[suite.tasks[0].task_id])
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget" and run.finished_at
    assert run.total_tokens == expected_tokens
    results = engine.repo.list_task_results(run.run_id)
    assert {row.status for row in results} == {"ok", "budget_aborted"}


def test_judge_is_blind_and_weighted(
    settings: Settings,
    tmp_path: Path,
    variants: dict[str, LoadedPromptVariant],
) -> None:
    task = _task()
    execution = TrialExecution(final_output="done")
    score = DeterministicScorer().score(task, execution, {}, {}, 5)
    payload = [
        {"name": "Accuracy", "score": 0.8, "rationale": "Matches"},
        {"name": "Format", "score": 0.4, "rationale": "Partial"},
    ]
    source = 'emit("item.completed", item={"type":"agent_message","text":'
    capture = _fake_codex(
        settings, tmp_path, _START + source + repr(json.dumps(payload)) + "})\n" + _USAGE
    )
    result = CodexOAuthJudge(settings).judge(task, "done", score, lambda _: None)
    assert result.weighted_score == pytest.approx(0.7)
    observed = json.loads(capture.read_text())
    assert {"read-only", "shell_tool", "unified_exec", "apps"} <= set(observed["args"])
    assert observed["instructions"] is None
    assert BASE not in observed["prompt"]
    assert variants[BASE].system_prompt not in observed["prompt"]
    assert "example-secret-answer-marker" not in observed["prompt"]
    payload[0]["score"] = 1.01
    _fake_codex(settings, tmp_path, _START + source + repr(json.dumps(payload)) + "})\n" + _USAGE)
    with pytest.raises(EvalError, match="invalid criterion"):
        CodexOAuthJudge(settings).judge(task, "done", score, lambda _: None)


@respx.mock
def test_api_runner(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = "https://example.test/v1/responses"
    settings.openai_responses_url = endpoint
    runner = OpenAIAPIRunner(settings)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        runner.preflight_check()
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    usage = {"input_tokens": 12, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 2}}
    route = respx.post(endpoint).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "call_1",
                            "arguments": '{"path":"example.txt"}',
                        },
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]},
                    ],
                },
            ),
        ]
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = runner.run(task, variants[BASE], sandbox, lambda _: None)
    assert result.status == "ok"
    assert result.final_output == "done"
    assert result.usage.total == 34 and result.usage.cached_input_tokens == 4
    assert result.turns == 2 and route.call_count == 2
    continued = json.loads(route.calls.last.request.content)
    assert continued["input"][-1] == {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": "before",
    }


def test_metrics() -> None:
    task = _task()
    other = _task(task_id="second", expected_tools=["read_file"])
    tasks = {item.task_id: item for item in (task, other)}
    records = [
        TaskResultRecord(
            run_id="run",
            variant_id=BASE,
            variant_sha256="baseline",
            task_id=task.task_id,
            trial_index=index,
            passed_one_shot=index != 2,
            input_tokens=100,
            cached_input_tokens=10,
            output_tokens=20,
            reasoning_output_tokens=5,
            intent_fulfillment_score=0.5,
            latency_ms=100 * (index + 1),
            turns=2,
        )
        for index in range(3)
    ]
    result = aggregate_variant_metrics(records, tasks, "gpt-5.4")
    assert (
        result.tool_call_accuracy
        == result.argument_validity_rate
        == result.tool_selection_accuracy
        == 1
    )
    assert result.one_shot_pass_rate == pytest.approx(2 / 3)
    assert result.error_rate == pytest.approx(1 / 3)
    assert result.intent_fulfillment_rate == 0.5
    assert result.pass_variance == pytest.approx(2 / 9)
    assert result.pass_at_k_consistency == 0
    assert result.latency_p50_ms == 200 and result.latency_p95_ms == 290
    assert result.avg_turns == 2 and result.redundant_tool_call_rate == 0
    assert result.total_tokens == 360 and result.reasoning_output_tokens == 15
    assert result.accuracy_per_1k_tokens == pytest.approx(2000 / 360)
    assert result.cost_per_success_usd == pytest.approx(result.estimated_cost_usd / 2)
    assert result.by_category["code_edit"].trials_total == 3
    candidate = [
        row.model_copy(
            update={
                "task_id": other.task_id,
                "variant_id": COMPACT,
                "variant_sha256": "candidate",
                "input_tokens": 40,
                "passed_one_shot": False,
            }
        )
        for row in records
    ]
    comparison = aggregate_variant_metrics(candidate, tasks, "gpt-5.4", baseline=result)
    assert comparison.token_savings_pct == 50
    assert comparison.cost_per_success_usd is None
    assert comparison.tool_call_accuracy == 0
    assert comparison.delta_vs_baseline["one_shot_pass_rate"] == pytest.approx(-2 / 3)
    assert comparison.delta_vs_baseline["cost_per_success_usd"] is None
    zero = result.model_copy(update={"total_tokens": 0})
    assert (
        aggregate_variant_metrics(candidate, tasks, "mock", baseline=zero).token_savings_pct is None
    )


def test_prompt_leakage_blocks_before_execution(
    suite: BenchmarkSuite,
    variants: dict[str, LoadedPromptVariant],
    settings: Settings,
) -> None:
    def unexpected(*_args: object) -> TrialExecution:
        pytest.fail("runner called before leakage validation")

    engine = EvalEngine(settings, runner=MockLLMRunner(unexpected))
    leaked = variants[BASE].model_copy(
        update={"system_prompt": suite.tasks[0].leakage_sentinels[0]}
    )
    with pytest.raises(PromptValidationError, match="leakage"):
        engine.run(suite, {BASE: leaked}, "mock", task_ids=[suite.tasks[-1].task_id])
    assert not settings.db_path.exists()


def test_live_judge_does_not_receive_echoed_variant(
    settings: Settings,
    tmp_path: Path,
    suite: BenchmarkSuite,
    variants: dict[str, LoadedPromptVariant],
) -> None:
    task = suite.tasks[0]
    criteria = [{"name": item.name, "score": 0.5, "rationale": "Partial"} for item in task.rubric]
    capture = _fake_codex(
        settings,
        tmp_path,
        f"if 'read-only' in sys.argv:\n    answer = {json.dumps(criteria)!r}\n"
        "else:\n    answer = 'baseline_standard_v1\\n' + Path('AGENTS.md').read_text()\n"
        + _START
        + 'emit("item.completed", item={"type":"agent_message","text":answer})\n'
        + 'if "read-only" in sys.argv:\n'
        + '    emit("turn.completed", usage={"input_tokens":2000,"output_tokens":500})\n'
        + "else:\n    "
        + _USAGE,
    )
    engine = EvalEngine(settings)
    summary = engine.run(suite, {BASE: variants[BASE]}, "codex-oauth", task_ids=[task.task_id])
    assert summary.run.total_tokens == 2528
    assert summary.variants[0].total_tokens == 28
    assert summary.variants[0].intent_fulfillment_rate == pytest.approx(0.5)
    submitted = json.loads(json.loads(capture.read_text())["prompt"].split("\n", 1)[1])
    assert submitted["submission"] == "[redacted]\n[redacted]"


@respx.mock
def test_api_retry_after(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    delays: list[float] = []
    monkeypatch.setattr("playbook.eval.runners.sleep", delays.append)
    endpoint = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "4"}),
            httpx.Response(
                200, json={"usage": {"input_tokens": 1, "output_tokens": 1}, "output": []}
            ),
        ]
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.status == "ok"
    assert endpoint.call_count == 2
    assert delays == [4]


def test_read_sandbox_file_rejects_root_dot() -> None:
    with TaskSandbox(_task()) as sandbox:
        with pytest.raises(SandboxViolationError):
            read_sandbox_file(sandbox.root, ".")
        with pytest.raises(SandboxViolationError):
            read_sandbox_file(sandbox.root, "./")


@respx.mock
def test_api_runner_caps_by_run_tokens_and_handles_malformed_calls(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.max_tokens_per_task = 40_000
    settings.max_run_tokens = 2_000
    route = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "call_bad",
                            "arguments": None,
                        }
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                    ],
                },
            ),
        ]
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.status == "ok"
    assert result.tool_calls[0].is_error is True
    first_request = json.loads(route.calls[0].request.content)
    assert first_request["max_output_tokens"] < settings.max_run_tokens

    respx.post(settings.openai_responses_url).mock(
        return_value=httpx.Response(
            200,
            json={
                "usage": {"input_tokens": 5, "output_tokens": 5},
                "output": [{"type": "function_call", "name": "read_file", "arguments": "{}"}],
            },
        )
    )
    with TaskSandbox(task) as sandbox:
        missing_id = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert missing_id.status == "error"
    assert missing_id.error_message == "Responses API returned malformed function call."


def test_summary_prefers_baseline_standard_regardless_of_order(
    suite: BenchmarkSuite,
    settings: Settings,
) -> None:
    loaded = load_all_variants(Path("prompts"))
    ordered = {
        "baseline_verbose_v1": loaded["baseline_verbose_v1"],
        BASE: loaded[BASE],
        COMPACT: loaded[COMPACT],
    }
    summary = EvalEngine(settings).run(suite, ordered, "mock", 1, task_ids=[suite.tasks[0].task_id])
    by_id = {item.variant_id: item for item in summary.variants}
    assert by_id[BASE].token_savings_pct == pytest.approx(0.0)
    verbose_savings = by_id["baseline_verbose_v1"].token_savings_pct
    compact_savings = by_id[COMPACT].token_savings_pct
    assert verbose_savings is not None and verbose_savings < 0
    assert compact_savings is not None and compact_savings > 0


def test_pinned_workspace_writes_and_lists() -> None:
    with TaskSandbox(_task()) as sandbox:
        root = sandbox.root
        write_sandbox_file(root, "nested/result.txt", b"first")
        write_sandbox_file(root, "nested/result.txt", b"second")
        assert read_sandbox_file(root, "nested/result.txt") == b"second"
        assert list_sandbox_dir(root, "./") == ["example.txt", "nested"]
        (root / "linked_dir").symlink_to(root / "nested", target_is_directory=True)
        (root / "linked_file").symlink_to(root / "example.txt")
        os.link(root / "example.txt", root / "hard_link")

        for name in ("linked_dir", "linked_file"):
            with pytest.raises((OSError, SandboxViolationError)):
                list_sandbox_dir(root, name)
        for name in ("linked_dir/result.txt", "linked_file", "hard_link", "./"):
            with pytest.raises((OSError, SandboxViolationError)):
                write_sandbox_file(root, name, b"changed")
        assert (root / "example.txt").read_bytes() == b"before"
        assert (root / "nested/result.txt").read_bytes() == b"second"


@pytest.mark.parametrize("limit", ["tokens", "cost"])
def test_concurrent_budget_reservations(settings: Settings, limit: str) -> None:
    settings.max_run_tokens = 100 if limit == "tokens" else 1000
    settings.max_eval_usd = 0.00085 if limit == "cost" else 10.0
    ledger = _BudgetLedger(settings)
    barrier = Barrier(2)

    def request() -> bool:
        barrier.wait(timeout=5)
        try:
            reservation = ledger.reserve(
                settings.openai_model, 40, 0, max_request_tokens=90, min_output_tokens=50
            )
        except BudgetExceededError:
            return False
        assert reservation.output_tokens == 50
        ledger.reconcile(reservation, TrialUsage(input_tokens=40, output_tokens=50))
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(lambda _: request(), range(2))) == 1
    assert ledger.reserved_tokens == 0 and ledger.tokens == 90


def test_budget_reservation_reconciles_and_releases(settings: Settings) -> None:
    ledger = _BudgetLedger(settings)
    model = settings.openai_model
    first = ledger.reserve(model, 100, 0, max_request_tokens=200)
    second = ledger.reserve(model, 50, 0, max_request_tokens=150)
    ledger.reconcile(first, TrialUsage(input_tokens=80, cached_input_tokens=20, output_tokens=10))
    assert ledger.tokens == 90
    assert ledger.cost == Decimal("0.000305")
    assert ledger.reserved_tokens == 150
    assert ledger.reserved_cost == pytest.approx(second.cost)
    ledger.release(second)
    assert ledger.reserved_tokens == 0
    assert ledger.reserved_cost == 0


@respx.mock
def test_api_reserves_again_before_continuation(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.max_tokens_per_task = 4_000
    settings.max_run_tokens = 5_000
    settings.model_token_prices = {settings.openai_model: (1.0, 1.0, 1.0)}
    settings.max_eval_usd = 0.0025
    route = respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "usage": {"input_tokens": 2300, "output_tokens": 100},
            "output": [
                {
                    "type": "function_call",
                    "name": "read_file",
                    "call_id": "read_1",
                    "arguments": '{"path":"example.txt"}',
                }
            ],
        },
    )
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(BudgetExceededError, match="Insufficient token or cost"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api")
    assert route.call_count == 1
    request = json.loads(route.calls[0].request.content)
    output_limit = request.pop("max_output_tokens")
    assert estimate_tokens(json.dumps(request)) + output_limit == 2500
    assert engine.last_summary is not None
    row = engine.repo.list_task_results(engine.last_summary.run.run_id)[0]
    assert row.turns == 1 and row.status == "budget_aborted"
    assert engine.last_summary.run.total_tokens == 2400


def _fixture_suite(suite: BenchmarkSuite) -> BenchmarkSuite:
    return suite.model_copy(update={"tasks": [_task()]})


def test_judge_budget_failure_preserves_pass(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    settings.max_tokens_per_task = 12_000
    capture = _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.completed", item={"type":"agent_message","text":"done"})\n'
        + 'emit("turn.completed", usage={"input_tokens":11999,"output_tokens":1})\n',
    )
    engine = EvalEngine(settings)
    with pytest.raises(BudgetExceededError, match="Insufficient"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth")
    assert "read-only" not in json.loads(capture.read_text())["args"]
    assert engine.last_summary is not None
    row = engine.repo.list_task_results(engine.last_summary.run.run_id)[0]
    assert row.status == "ok" and row.passed_one_shot
    assert row.trace_json["judge_status"] == "budget_aborted"
    assert row.trace_json["intent_score_value"] is None


def test_delegate_mcp_handshake_and_scope(settings: Settings) -> None:
    def rpc(index: int, method: str, **params: object) -> dict[str, object]:
        return {"jsonrpc": "2.0", "id": index, "method": method, "params": params}

    def delegate(index: int, access: str, path: str) -> dict[str, object]:
        return rpc(
            index,
            "tools/call",
            name="delegate",
            arguments={"task": "Read a fixture", "access": access, "paths": [path]},
        )

    with TaskSandbox(_task()) as sandbox:
        requests = [
            rpc(1, "initialize", protocolVersion="2024-11-05"),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            rpc(2, "tools/list"),
            delegate(3, "read_only", "example.txt"),
            delegate(4, "write", "example.txt"),
            delegate(5, "read_only", "../example.txt"),
        ]
        result = subprocess.run(
            [sys.executable, "-m", "playbook.eval.delegate_mcp", "--root", str(sandbox.root)],
            cwd=sandbox.root,
            input="\n".join(map(json.dumps, requests)),
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        responses = {
            item["id"]: item["result"] for item in map(json.loads, result.stdout.splitlines())
        }
        assert responses[1]["capabilities"] == {"tools": {}}
        assert (
            responses[2]["tools"][0]["inputSchema"]
            == tool_definitions(["delegate"], {})[0]["parameters"]
        )
        assert json.loads(responses[3]["content"][0]["text"])["findings"] == [
            {"source": "example.txt", "content": "before"}
        ]
        assert not responses[3]["isError"]
        assert responses[4]["isError"] and responses[5]["isError"]

        base = (settings, sandbox.root, settings.openai_model)
        enabled = _codex_args(*base, False, None, delegate=True)
        disabled = _codex_args(*base, False, None)
        judge = _codex_args(*base, True, None, delegate=True)
        for argv in (enabled, disabled, judge):
            assert argv[argv.index("multi_agent") - 1] == "--disable"
            assert argv[argv.index("multi_agent_v2") - 1] == "--disable"
        assert f"mcp_servers.playbook_delegate.command={json.dumps(sys.executable)}" in enabled
        assert (
            "mcp_servers.playbook_delegate.args="
            + json.dumps(["-m", "playbook.eval.delegate_mcp", "--root", str(sandbox.root)])
            in enabled
        )
        assert "mcp_servers={}" in disabled and "mcp_servers={}" in judge


def test_codex_delegate_events(
    settings: Settings, variants: dict[str, LoadedPromptVariant], tmp_path: Path
) -> None:
    event = {
        "type": "mcp_tool_call",
        "server": "playbook_delegate",
        "tool": "delegate",
        "status": "completed",
        "arguments": {"task": "Read a fixture", "access": "read_only", "paths": ["example.txt"]},
        "result": {"isError": True},
    }
    capture = _fake_codex(
        settings, tmp_path, _START + f'emit("item.completed", item={event!r})\n' + _USAGE
    )
    task = _task(available_tools=["delegate"])
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.tool_calls == [
        ObservedToolCall(
            tool="delegate",
            arguments=event["arguments"],
            is_error=True,
            started_seq=None,
            completed_seq=2,
        )
    ]
    assert any(
        arg.startswith("mcp_servers.playbook_delegate.command=")
        for arg in json.loads(capture.read_text())["args"]
    )


@respx.mock
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout])
def test_api_retry_depends_on_transmission(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
    failure: type[httpx.RequestError],
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.sleep", lambda _: None)
    settings.openai_responses_url = "https://example.test/v1/responses"
    route = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            failure("fixture"),
            httpx.Response(
                200, json={"usage": {"input_tokens": 1, "output_tokens": 1}, "output": []}
            ),
        ]
    )
    task = _task()
    runner = OpenAIAPIRunner(settings)
    with TaskSandbox(task) as sandbox:
        if failure is httpx.ConnectError:
            assert runner.run(task, variants[BASE], sandbox, lambda _: None).usage.total == 2
            assert route.call_count == 2
        else:
            with pytest.raises(TrialInterrupted, match="usage is unknown") as exc:
                runner.run(task, variants[BASE], sandbox, lambda _: None)
            assert isinstance(exc.value.reason, BudgetExceededError)
            assert exc.value.execution.turns == 1 and route.call_count == 1


def test_codex_oversized_line_preserves_trace(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("playbook.eval.runners.MAX_STREAM_LINE_BYTES", 256)
    monkeypatch.setattr("playbook.eval.runners.MAX_RAW_EVENTS", 1)
    _fake_codex(settings, tmp_path, _START + _USAGE + 'print("x" * 512, flush=True)\n')
    with TaskSandbox(_task()) as sandbox, pytest.raises(TrialInterrupted, match="line byte") as exc:
        CodexOAuthRunner(settings).run(_task(), variants[BASE], sandbox, lambda _: None)
    assert exc.value.execution.raw_events == [{"type": "turn.started"}]
    assert exc.value.execution.raw_events_truncated
    assert exc.value.execution.usage.total == 28


def test_codex_cumulative_stream_limit(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("playbook.eval.runners.MAX_STREAM_TOTAL_BYTES", 512)
    _fake_codex(settings, tmp_path, _START + 'print("line\\n" * 200, file=sys.stderr)\n')
    with TaskSandbox(_task()) as sandbox, pytest.raises(TrialInterrupted, match="stream byte"):
        CodexOAuthRunner(settings).run(_task(), variants[BASE], sandbox, lambda _: None)


def test_output_and_snapshot_byte_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("playbook.eval.sandbox.MAX_COMMAND_OUTPUT_BYTES", 32)
    monkeypatch.setattr("playbook.eval.sandbox._isolated_argv", lambda _root, argv: argv)
    with TaskSandbox(_task()) as sandbox:
        code, _, stderr = run_sandbox_command(
            sandbox.root,
            ["python", "-c", "import sys; print('x'*20); print('y'*20, file=sys.stderr)"],
            5,
        )
        assert code != 0 and "truncated" in stderr
        write_sandbox_file(sandbox.root, "second.txt", b"123456")
        with pytest.raises(SandboxViolationError, match="file byte limit"):
            read_sandbox_file(sandbox.root, "second.txt", max_file_bytes=5)
        with pytest.raises(SandboxViolationError, match="file byte limit"):
            sandbox.snapshot_final_files(max_file_bytes=5)
        with pytest.raises(SandboxViolationError, match="snapshot byte limit"):
            sandbox.snapshot_final_files(max_total_bytes=11)


@pytest.mark.parametrize("symlinked", [False, True])
def test_bwrap_mounts_venv_and_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, symlinked: bool
) -> None:
    base, venv = tmp_path / "base", tmp_path / "venv"
    for prefix in (base, venv):
        (prefix / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("fixture")
    (base / "bin/python").touch()
    (venv / "bin/python").symlink_to(base / "bin/python")
    lexical_venv = venv
    if symlinked:
        lexical_venv = tmp_path / "linked-venv"
        lexical_venv.symlink_to(venv, target_is_directory=True)
    library = lexical_venv / "site-packages"
    library.mkdir()
    monkeypatch.setattr("playbook.eval.sandbox.sysconfig.get_path", lambda _: str(library))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(sys, "prefix", str(lexical_venv))
    monkeypatch.setattr(sys, "executable", str(lexical_venv / "bin/python"))
    monkeypatch.setattr("playbook.eval.sandbox.shutil.which", lambda _: "/usr/bin/bwrap")
    args = _isolated_argv(tmp_path / "workspace", [sys.executable])
    mounts = {args[i + 1] for i, arg in enumerate(args) if arg == "--ro-bind"}
    assert {
        str(base.resolve()),
        str(venv.resolve()),
        str((base / "bin").resolve()),
        str((venv / "bin").resolve()),
    } <= mounts
    pairs = [(args[i + 1], args[i + 2]) for i, arg in enumerate(args) if arg == "--ro-bind"]
    for source in (venv, venv / "bin", library.resolve()):
        lexical = lexical_venv / source.relative_to(venv)
        assert (str(source), str(lexical)) in pairs
        assert (str(source), str(source)) in pairs
    assert (str(base), str(base)) in pairs
    assert len({dest for _, dest in pairs}) == len(pairs)
    assert pairs == sorted(pairs, key=lambda pair: Path(pair[1]).parts)


@respx.mock
@pytest.mark.parametrize(
    ("malformed_usage", "output", "message"),
    [
        (True, 42, "usage could not be verified"),
        (False, 42, "malformed output"),
        (False, [1], "malformed output"),
        (False, [{"type": "message", "content": "hello"}], "malformed message content"),
        (
            False,
            [{"type": "function_call", "name": "   ", "call_id": "id"}],
            "malformed function call",
        ),
    ],
)
def test_malformed_api_response_persists(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
    malformed_usage: bool,
    output: object,
    message: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    usage: dict[str, object] = {"input_tokens": 12, "output_tokens": 3}
    if malformed_usage:
        usage["input_tokens_details"] = []
    response = {"usage": usage, "output": output}
    respx.post(settings.openai_responses_url).respond(200, json=response)
    engine = EvalEngine(settings, use_judge=False)
    if malformed_usage:
        with pytest.raises(BudgetExceededError, match=message):
            engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api")
    else:
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api")
    assert engine.last_summary is not None
    row = engine.repo.list_task_results(engine.last_summary.run.run_id)[0]
    expected_response = (
        {
            **response,
            "output": [
                {**item, "executed": False}
                if isinstance(item, dict) and item.get("type") == "function_call"
                else item
                for item in output
            ],
        }
        if isinstance(output, list)
        else response
    )
    assert row.trace_json["raw_events"] == [expected_response]
    assert row.status == ("budget_aborted" if malformed_usage else "error")
    assert row.error_message and message in row.error_message
    assert row.input_tokens == (0 if malformed_usage else 12)
    assert row.output_tokens == (0 if malformed_usage else 3)
    assert engine.last_summary.run.total_tokens == (0 if malformed_usage else 15)


@pytest.mark.parametrize(
    "task_id,path,is_error,correct",
    [
        ("bench_dock_restock", "counts/november.csv", False, 0),
        ("bench_missing_schedule", "export/today_slots.csv", True, 1),
        ("bench_missing_schedule", "export/recovery_note.txt", True, 0),
    ],
)
def test_tool_selection_and_argument_validity(
    suite: BenchmarkSuite, task_id: str, path: str, is_error: bool, correct: int
) -> None:
    task = next(task for task in suite.tasks if task.task_id == task_id)
    result = DeterministicScorer().score(
        task,
        TrialExecution(
            tool_calls=[
                ObservedToolCall(tool="read_file", arguments={"path": path}, is_error=is_error)
            ]
        ),
        {},
        {},
        5,
    )
    assert result.tool_calls_total == result.tool_calls_argument_valid == 1
    assert result.tool_calls_selection_correct == int(task_id == "bench_missing_schedule")
    assert result.tool_calls_correct == correct


@respx.mock
def test_layered_skill_api_and_codex(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    variant = load_all_variants(Path("prompts"))["opt_cache_layered_v1"]
    skills = variant.manifest.layered_skills
    name = "code_change"
    assert all(key in system_instructions(variant) for key in skills)
    assert all(body not in system_instructions(variant) for body in skills.values())
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    usage = {"input_tokens": 12, "output_tokens": 3}
    route = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            "type": "function_call",
                            "name": "load_skill",
                            "call_id": "skill_1",
                            "arguments": json.dumps({"name": name}),
                        }
                    ],
                },
            ),
            httpx.Response(200, json={"usage": usage, "output": []}),
        ]
    )
    task = _task(
        assertions=[
            {"kind": "only_paths_modified", "paths": []},
            {"kind": "max_tool_calls", "limit": 0},
        ]
    )
    expected = [{"name": name, "turn": 1, "chars": len(skills[name])}]
    with TaskSandbox(task) as sandbox:
        api = OpenAIAPIRunner(settings).run(task, variant, sandbox, lambda _: None)
    assert api.loaded_skills == expected and not api.tool_calls
    first = json.loads(route.calls[0].request.content)
    assert all(body not in first["instructions"] for body in skills.values())
    schema = next(tool for tool in first["tools"] if tool["name"] == "load_skill")
    assert schema["parameters"]["properties"]["name"]["enum"] == sorted(skills)
    second = json.loads(route.calls[1].request.content)
    assert second["input"][-1]["output"] == skills[name]
    assert not any(
        body in json.dumps(second["input"]) for key, body in skills.items() if key != name
    )
    capture = _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.completed", item={"type":"command_execution",'
        + '"command":"cat -- .playbook_skills/code_change.md","exit_code":0})\n'
        + 'emit("item.completed", item={"type":"agent_message","text":'
        + 'Path(".playbook_skills/code_change.md").read_text()})\n'
        + _USAGE,
    )
    with TaskSandbox(task) as sandbox:
        codex = CodexOAuthRunner(settings).run(task, variant, sandbox, lambda _: None)
        final = sandbox.snapshot_final_files(sandbox.harness_injected_paths)
        assert DeterministicScorer().score(task, codex, sandbox.initial_files, final, 5).passed_all
    assert codex.final_output == skills[name]
    assert codex.loaded_skills == expected and not codex.tool_calls
    instructions = json.loads(capture.read_text())["instructions"]
    assert ".playbook_skills/<name>.md" in instructions
    assert all(body not in instructions for body in skills.values())


def test_invalid_live_judge_and_historical_prices(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    model, judge_model = settings.openai_model, settings.judge_model
    settings.model_token_prices = {model: (3.0, 1.0, 7.0), judge_model: (1.0, 0.5, 5.0)}
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.completed", item={"type":"agent_message","text":'
        + '"invalid JSON" if "read-only" in sys.argv else "done"})\n'
        + _USAGE,
    )
    engine = EvalEngine(settings)
    fixture_suite = _fixture_suite(suite)
    summary = engine.run(fixture_suite, {BASE: variants[BASE]}, "codex-oauth")
    row = engine.repo.list_task_results(summary.run.run_id)[0]
    assert row.status == "ok" and row.passed_one_shot and row.error_count == 0
    assert row.trace_json["judge_status"] == "error"
    assert row.trace_json["intent_score_source"] == "missing"
    assert row.trace_json["intent_score_value"] is None
    metrics = summary.variants[0]
    assert metrics.one_shot_pass_rate == 1.0
    assert metrics.intent_fulfillment_rate is None
    assert metrics.judge_scored_trials == 0 and metrics.judge_coverage_rate == 0.0
    persisted = engine.repo.get_eval_run(summary.run.run_id)
    assert persisted is not None
    prices = prices_from_run_config(persisted.config_json)
    assert prices == settings.model_token_prices
    settings.model_token_prices = {model: (100.0, 100.0, 100.0)}
    refreshed = aggregate_variant_metrics(
        [row], {"example": fixture_suite.tasks[0]}, model, prices=prices
    )
    assert refreshed.estimated_cost_usd == metrics.estimated_cost_usd


@pytest.mark.parametrize("parallel", [False, True])
def test_codex_reservation_covers_multiple_large_turns(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    parallel: bool,
) -> None:
    settings.max_concurrency = 2
    settings.max_tokens_per_task = 8_000
    settings.max_run_tokens = 16_000 if parallel else 14_000
    path = tmp_path / "waiter-ready"
    # Hold the first reservation until a concurrent worker has reached the wait path.
    consume = _BudgetLedger.consume

    def checked_consume(
        ledger: _BudgetLedger, reservation: _Reservation, usage: TrialUsage
    ) -> None:
        consume(ledger, reservation, usage)
        assert reservation in ledger._active
        assert reservation.tokens in {5_500, 3_000}
        if not parallel:
            assert ledger.reserved_tokens == reservation.tokens

    class WaitingCondition(Condition):
        def wait(self, timeout: float | None = None) -> bool:
            path.touch()
            return super().wait(timeout)

    if not parallel:
        monkeypatch.setattr("playbook.eval.engine.Condition", WaitingCondition)
    monkeypatch.setattr(_BudgetLedger, "consume", checked_consume)
    large_usage = 'emit("turn.completed", usage={"input_tokens":2000,"output_tokens":500})\n'
    _fake_codex(
        settings,
        tmp_path,
        "import time\n"
        f"signal = Path({str(path)!r})\n"
        f"parallel = {parallel!r}\n"
        "if parallel: signal.with_name(f'launched-{Path.cwd().name}').touch()\n"
        "def ready():\n"
        "    if parallel: return len(list(signal.parent.glob('launched-*'))) == 2\n"
        "    return signal.exists()\n"
        "deadline = time.monotonic() + 5\n"
        "while not ready() and time.monotonic() < deadline: time.sleep(0.01)\n"
        "assert ready()\n" + _START + large_usage + _START + large_usage,
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 2)
    if parallel:
        assert len(list(tmp_path.glob("launched-*"))) == 2
    else:
        assert path.exists()
    assert summary.run.status == "completed" and summary.run.total_tokens == 10_000
    rows = engine.repo.list_task_results(summary.run.run_id)
    assert len(rows) == 2
    assert all(row.status == "ok" and row.turns == 2 for row in rows)


@pytest.mark.parametrize("limit", ["tokens", "cost"])
def test_codex_declines_launch_without_full_task_headroom(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    limit: str,
) -> None:
    settings.max_tokens_per_task = 10_000
    if limit == "tokens":
        settings.max_run_tokens = 16_000
        first_usage = '{"input_tokens": 6500, "output_tokens": 500}'
    else:
        settings.max_run_tokens = 50_000
        settings.max_eval_usd = 0.20
        first_usage = '{"input_tokens": 1000, "output_tokens": 4000}'
    counter = tmp_path / "calls.txt"
    _fake_codex(
        settings,
        tmp_path,
        f"path = Path({str(counter)!r})\n"
        "count = int(path.read_text()) + 1 if path.exists() else 1\n"
        "path.write_text(str(count))\n" + _START + f'emit("turn.completed", usage={first_usage})\n',
    )
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(BudgetExceededError, match="Insufficient token or cost"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 2)
    assert counter.read_text() == "1"
    assert engine.last_summary is not None
    rows = engine.repo.list_task_results(engine.last_summary.run.run_id)
    assert [row.status for row in rows] == ["ok", "budget_aborted"]
    assert rows[1].turns == 0


@respx.mock
def test_concurrent_api_workers_wait_for_released_headroom(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.max_concurrency = 2
    settings.max_run_tokens = 5_000
    settings.openai_responses_url = "https://example.test/v1/responses"
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    waiting = Event()

    class WaitingCondition(Condition):
        def wait(self, timeout: float | None = None) -> bool:
            waiting.set()
            return super().wait(timeout)

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        allowance = payload.pop("max_output_tokens")
        if estimate_tokens(json.dumps(payload)) + allowance == settings.max_run_tokens:
            assert waiting.wait(timeout=5)
        return httpx.Response(
            200, json={"usage": {"input_tokens": 10, "output_tokens": 5}, "output": []}
        )

    monkeypatch.setattr("playbook.eval.engine.Condition", WaitingCondition)
    route = respx.post(settings.openai_responses_url).mock(side_effect=respond)
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    assert waiting.is_set() and route.call_count == 2
    assert summary.run.status == "completed" and summary.run.total_tokens == 30
    assert all(row.status == "ok" for row in engine.repo.list_task_results(summary.run.run_id))


def test_codex_file_trace_has_cumulative_byte_limit(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cap = 1_048_576
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", cap)
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'Path("example.txt").write_text("x" * 409600)\n'
        + "for i in range(3):\n"
        + '    emit("item.completed", item={"id":str(i),"type":"file_change",'
        + '"changes":[{"path":"example.txt","kind":"update"}]})\n'
        + _USAGE,
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.tool_trace_truncated
    assert len(result.tool_calls) == 3
    assert all(
        call.arguments is not None and call.arguments["path"] == "example.txt"
        for call in result.tool_calls
    )
    assert [len(str((call.arguments or {}).get("content", ""))) for call in result.tool_calls] == [
        409600,
        409600,
        0,
    ]
    assert sum(len(json.dumps(call.arguments).encode()) for call in result.tool_calls) <= cap
    assert [event["item"]["id"] for event in result.raw_events if "item" in event] == [
        "0",
        "1",
        "2",
    ]


@respx.mock
def test_judge_launch_failure_persists_successful_model_result(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.openai_responses_url = "https://example.test/v1/responses"
    codex_script = tmp_path / "vanishing-codex"
    codex_script.write_text(
        f"#!{sys.executable}\nprint('Logged in using ChatGPT')\nraise SystemExit(0)\n"
    )
    codex_script.chmod(0o700)
    settings.codex_bin = str(codex_script)
    monkeypatch.setenv("OPENAI_API_KEY", "mock")

    def respond_then_break_judge(_request: httpx.Request) -> httpx.Response:
        codex_script.unlink(missing_ok=True)
        return httpx.Response(
            200,
            json={
                "usage": {"input_tokens": 10, "output_tokens": 5},
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                ],
            },
        )

    route = respx.post(settings.openai_responses_url).mock(side_effect=respond_then_break_judge)
    engine = EvalEngine(settings, judge=CodexOAuthJudge(settings))
    with pytest.raises(ConfigError, match="Unable to launch the Codex CLI"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    assert route.call_count == 1
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "failed" and run.total_tokens == 15
    (row,) = engine.repo.list_task_results(run.run_id)
    assert row.status == "ok" and row.passed_one_shot
    assert row.input_tokens == 10 and row.output_tokens == 5
    assert row.trace_json["judge_status"] == "error"
    assert row.trace_json["judge_error"] == "Unable to launch the Codex CLI."
    assert row.trace_json["intent_score_source"] == "missing"
    assert row.trace_json["intent_score_value"] is None


@respx.mock
def test_connect_retry_exhaustion_releases_budget_for_next_trial(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.openai_responses_url = "https://example.test/v1/responses"
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.sleep", lambda _: None)
    route = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.ConnectError("fixture"),
            httpx.ConnectError("fixture"),
            httpx.ConnectError("fixture"),
            httpx.Response(
                200, json={"usage": {"input_tokens": 10, "output_tokens": 5}, "output": []}
            ),
        ]
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    assert route.call_count == 4
    assert summary.run.status == "completed" and summary.run.total_tokens == 15
    first, second = engine.repo.list_task_results(summary.run.run_id)
    assert first.status == "error" and first.input_tokens == first.output_tokens == 0
    assert first.error_message and "before sending" in first.error_message
    assert second.status == "ok" and second.input_tokens == 10 and second.output_tokens == 5


def test_unknown_tool_earns_no_validity_or_selection_credit() -> None:
    call = ObservedToolCall(tool="read_flie", arguments={"path": "example.txt"}, is_error=False)
    score = DeterministicScorer().score(_task(), TrialExecution(tool_calls=[call]), {}, {}, 5)
    assert score.tool_calls_total == 1
    assert score.tool_calls_argument_valid == score.tool_calls_selection_correct == 0
    assert score.tool_calls_correct == 0


@pytest.mark.parametrize(("command", "path"), [("ls --", "."), ("ls -- -folder", "-folder")])
def test_ls_end_of_options(command: str, path: str) -> None:
    call = _command_call(command, False)
    assert call.tool == "list_files" and call.arguments == {"path": path}


@respx.mock
def test_api_tool_trace_truncation_does_not_change_tool_execution(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", 128)
    settings.openai_responses_url = "https://example.test/v1/responses"
    content = "é" * 128
    usage = {"input_tokens": 10, "output_tokens": 5}
    call = {"type": "function_call", "name": "write_file", "call_id": "write_1"}
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            **call,
                            "arguments": json.dumps({"path": "example.txt", "content": content}),
                        }
                    ],
                },
            ),
            httpx.Response(200, json={"usage": usage, "output": []}),
        ]
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
        assert read_sandbox_file(sandbox.root, "example.txt").decode() == content
    assert result.status == "ok" and result.tool_trace_truncated
    assert result.raw_events[0]["output"] == [call]
    (observed,) = result.tool_calls
    assert (
        observed.tool == "write_file"
        and observed.arguments is not None
        and observed.arguments["path"] == "example.txt"
        and observed.arguments.get("_truncated") is True
        and not observed.is_error
    )


def test_codex_stops_second_turn_after_exact_limit_and_allows_exact_exit(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    settings.max_tokens_per_task = 8_000
    settings.max_run_tokens = 8_000
    settings.max_turns = 2
    exact = 'emit("turn.completed", usage={"input_tokens": 7900, "output_tokens": 100})\n'
    _fake_codex(
        settings,
        tmp_path,
        _START + 'emit("item.completed", item={"type":"agent_message","text":"done"})\n' + exact,
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1)
    assert summary.run.status == "completed" and summary.run.total_tokens == 8_000

    # Starting a second turn after spending the 8,000-token reservation must abort before turn 2.
    _fake_codex(
        settings,
        tmp_path,
        _START
        + exact
        + _START
        + 'emit("turn.completed", usage={"input_tokens": 5, "output_tokens": 5})\n',
    )
    with pytest.raises(BudgetExceededError):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1)
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget"
    assert run.total_tokens == 8_000


def test_codex_full_task_reservation_prices_at_peak_unit_rate(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    settings.max_tokens_per_task = 8_000
    settings.max_run_tokens = 8_000
    settings.max_eval_usd = 0.05
    settings.model_token_prices = {settings.openai_model: (10.0, 0.0, 1.0)}
    _fake_codex(
        settings,
        tmp_path,
        _START + 'emit("turn.completed", usage={"input_tokens": 6000, "output_tokens": 100})\n',
    )
    engine = EvalEngine(settings, use_judge=False)
    plan = engine.dry_run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1)
    assert not plan.within_cost_budget
    assert any("peak unit rate" in warning for warning in plan.warnings)
    with pytest.raises(BudgetExceededError):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1)


def test_codex_dry_run_checks_full_task_token_launch_feasibility(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
) -> None:
    settings.max_tokens_per_task = 10_000
    settings.max_run_tokens = 9_000
    plan = EvalEngine(settings, use_judge=False).dry_run(
        _fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1
    )
    assert plan.estimated_total_tokens < settings.max_run_tokens
    assert not plan.within_token_budget
    assert any("full per-task token cap" in warning for warning in plan.warnings)


def test_codex_trace_truncation_preserves_command_identity_and_skill_load(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", 64)
    layered = load_all_variants(Path("prompts"))["opt_cache_layered_v1"]
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'Path("example.txt").write_text("x" * 200)\n'
        + 'emit("item.completed", item={"id":"f1","type":"file_change",'
        + '"changes":[{"path":"example.txt","kind":"update"}]})\n'
        + 'emit("item.completed", item={"id":"s1","type":"command_execution",'
        + '"command":"cat -- .playbook_skills/code_change.md",'
        + '"status":"completed","exit_code":0})\n'
        + 'emit("item.completed", item={"id":"r1","type":"command_execution",'
        + '"command":"cat example.txt","status":"completed","exit_code":0})\n'
        + 'emit("item.completed", item={"id":"m1","type":"agent_message","text":"done"})\n'
        + _USAGE,
    )
    task = _task(
        assertions=[
            {"kind": "tool_called", "tool": "read_file", "arguments": {"path": "example.txt"}},
            {"kind": "regex_match", "pattern": "done"},
        ]
    )
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, layered, sandbox, lambda _: None)
        final = sandbox.snapshot_final_files(sandbox.harness_injected_paths)
        score = DeterministicScorer().score(task, result, sandbox.initial_files, final, 5)
    assert result.tool_trace_truncated
    assert [entry["name"] for entry in result.loaded_skills] == ["code_change"]
    assert any(call.tool == "read_file" for call in result.tool_calls)
    assert (
        sum(
            len(json.dumps(call.arguments, ensure_ascii=True).encode())
            for call in result.tool_calls
        )
        <= 64
    )
    assert score.passed_all


@respx.mock
def test_judge_oserror_persists_model_result_and_stops_scheduling(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingJudge:
        def judge(self, *_args: object, **_kwargs: object) -> object:
            raise OSError("judge temp directory failed")

    settings.openai_responses_url = "https://example.test/v1/responses"
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    route = respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}],
        },
    )
    engine = EvalEngine(settings, judge=FailingJudge())  # type: ignore[arg-type]
    with pytest.raises(ConfigError, match="Judge execution failed"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    assert route.call_count == 1
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "failed" and run.total_tokens == 15
    (row,) = engine.repo.list_task_results(run.run_id)
    assert row.status == "ok" and row.passed_one_shot
    assert row.trace_json["judge_status"] == "error"
    assert row.trace_json["intent_score_source"] == "missing"


@respx.mock
def test_malformed_message_text_part_is_charged_error(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.openai_responses_url = "https://example.test/v1/responses"
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": {"done": True}}],
                }
            ],
        },
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
    assert summary.run.total_tokens == 15
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.status == "error" and not row.passed_one_shot
    assert row.input_tokens == 10 and row.output_tokens == 5


def test_unregistered_tool_in_available_tools_earns_no_selection_credit() -> None:
    task = _task(available_tools=["read_file", "read_flie"])
    call = ObservedToolCall(tool="read_flie", arguments={"path": "example.txt"}, is_error=False)
    score = DeterministicScorer().score(task, TrialExecution(tool_calls=[call]), {}, {}, 5)
    assert score.tool_calls_total == 1
    assert score.tool_calls_selection_correct == 0
    assert score.tool_calls_argument_valid == 0
    assert score.tool_calls_correct == 0


def test_trace_truncation_preserves_exact_argv_scoring_for_codex_and_api(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _task(
        available_tools=["run_command", "write_file"],
        expected_tools=["run_command"],
        sandbox_files=[{"path": "report.py", "content": "print('ok')\n"}],
        assertions=[
            {
                "kind": "tool_called",
                "tool": "run_command",
                "arguments": {"argv": ["python", "report.py"]},
            },
            {"kind": "regex_match", "pattern": "done"},
        ],
    )
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", 32)
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.completed", item={"id":"c1","type":"command_execution",'
        + '"command":"python report.py","status":"completed","exit_code":0})\n'
        + 'emit("item.completed", item={"id":"m1","type":"agent_message","text":"done"})\n'
        + _USAGE,
    )
    with TaskSandbox(task) as sandbox:
        codex_exec = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
        codex_score = DeterministicScorer().score(
            task, codex_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert codex_exec.tool_trace_truncated
    assert codex_score.passed_all
    assert codex_score.tool_calls_argument_valid == 1
    assert codex_score.tool_calls_selection_correct == 1
    assert codex_score.tool_calls_correct == 1

    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    with respx.mock:
        respx.post(settings.openai_responses_url).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {
                                "type": "function_call",
                                "name": "run_command",
                                "call_id": "cmd_1",
                                "arguments": json.dumps({"argv": ["python", "report.py"]}),
                            }
                        ],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {
                                "type": "message",
                                "content": [{"type": "output_text", "text": "done"}],
                            }
                        ],
                    },
                ),
            ]
        )
        with TaskSandbox(task) as sandbox:
            api_exec = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
            api_score = DeterministicScorer().score(
                task, api_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
            )
    assert api_exec.tool_trace_truncated
    assert api_score.passed_all
    assert api_score.tool_calls_argument_valid == 1
    assert api_score.tool_calls_selection_correct == 1
    assert api_score.tool_calls_correct == 1


def test_delegate_large_paths_cannot_bypass_trace_byte_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
) -> None:
    cap = 1_048_576
    big_paths = [f"dir/file_{idx:05d}.txt" for idx in range(20_000)]
    payload = {"task": "inspect", "access": "read_only", "paths": big_paths}
    _fake_codex(
        settings,
        tmp_path,
        _START
        + f"args = {payload!r}\n"
        + "for i in range(3):\n"
        + '    emit("item.completed", item={"id":str(i),"type":"mcp_tool_call",'
        + '"server":"playbook_delegate","tool":"delegate","arguments":args,"status":"completed"})\n'
        + _USAGE,
    )
    task = _task(available_tools=["delegate"])
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.tool_trace_truncated
    total_bytes = sum(
        len(json.dumps(call.arguments, ensure_ascii=True).encode("utf-8"))
        for call in result.tool_calls
    )
    assert total_bytes <= cap


def test_codex_exact_dollar_two_turn_run_succeeds_without_float_drift(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    settings.max_tokens_per_task = 8_000
    settings.max_run_tokens = 8_000
    settings.max_eval_usd = 0.12
    settings.max_turns = 2
    settings.model_token_prices = {settings.openai_model: (15.0, 15.0, 15.0)}
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("turn.completed", usage={"input_tokens": 4168, "output_tokens": 0})\n'
        + _START
        + 'emit("item.completed", item={"type":"agent_message","text":"done"})\n'
        + 'emit("turn.completed", usage={"input_tokens": 3832, "output_tokens": 0})\n',
    )
    summary = EvalEngine(settings, use_judge=False).run(
        _fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1
    )
    assert summary.run.status == "completed"
    assert summary.run.total_tokens == 8_000
    assert summary.run.estimated_cost_usd == pytest.approx(0.12)


def test_dry_run_models_remaining_judge_headroom_and_multi_trial_balance(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
) -> None:
    # Feasible live judge: runner uses ~1,500 tokens @ $1/1M ($0.0015), leaving ~8,500 tokens for
    # judge @ $10/1M ($0.085), totaling ~$0.0865 <= $0.095.
    judge_settings = settings.model_copy(
        update={
            "openai_model": "runner-model",
            "judge_model": "judge-model",
            "max_tokens_per_task": 10_000,
            "max_run_tokens": 10_000,
            "max_eval_usd": 0.095,
            "model_token_prices": {
                "runner-model": (1.0, 1.0, 1.0),
                "judge-model": (10.0, 10.0, 10.0),
            },
        }
    )
    feasible = EvalEngine(judge_settings, use_judge=True).dry_run(
        _fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1
    )
    assert feasible.within_token_budget and feasible.within_cost_budget

    # Multi-trial Codex balance: 2 trials of bench_dock_restock under 12,000 run / 8,000 task cap.
    dock_settings = settings.model_copy(
        update={"max_run_tokens": 12_000, "max_tokens_per_task": 8_000}
    )
    infeasible = EvalEngine(dock_settings, use_judge=False).dry_run(
        suite, {BASE: variants[BASE]}, "codex-oauth", 2, task_ids=["bench_dock_restock"]
    )
    assert infeasible.estimated_total_tokens <= dock_settings.max_run_tokens
    assert not infeasible.within_token_budget
    assert any(
        "trial #2" in warning and "bench_dock_restock" in warning for warning in infeasible.warnings
    )


def test_exact_trace_cap_boundary_omits_arguments_and_never_exceeds_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
) -> None:
    cap = 1_048_576
    base = {"task": "", "access": "read_only", "paths": ["a.txt"]}
    overhead = len(json.dumps(base, ensure_ascii=True).encode("utf-8"))
    payload = {**base, "task": "x" * (cap - overhead)}
    assert len(json.dumps(payload, ensure_ascii=True).encode("utf-8")) == cap
    payload_file = tmp_path / "payload.json"
    payload_file.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    _fake_codex(
        settings,
        tmp_path,
        _START
        + f"args = json.loads(Path({str(payload_file)!r}).read_text(encoding='utf-8'))\n"
        + "for i in range(3):\n"
        + '    emit("item.started", item={"id":str(i),"type":"mcp_tool_call",'
        + '"server":"playbook_delegate","tool":"delegate","arguments":args,'
        + '"status":"in_progress"})\n'
        + '    emit("item.completed", item={"id":str(i),"type":"mcp_tool_call",'
        + '"server":"playbook_delegate","tool":"delegate","arguments":args,"status":"completed"})\n'
        + _USAGE,
    )
    task = _task(available_tools=["delegate"])
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.status == "ok" and result.tool_trace_truncated
    serialized = result.model_dump(mode="json")["tool_calls"]
    assert len(serialized) == 3
    assert "arguments" in serialized[0]
    assert len(json.dumps(serialized[0]["arguments"], ensure_ascii=True).encode("utf-8")) == cap
    assert "arguments" not in serialized[1] and "arguments" not in serialized[2]
    total_arg_bytes = sum(
        len(json.dumps(item["arguments"], ensure_ascii=True).encode("utf-8"))
        for item in serialized
        if "arguments" in item
    )
    assert total_arg_bytes == cap
    assert len(result.tool_call_facts) == 3
    assert all(fact.tool == "delegate" and fact.arguments_valid for fact in result.tool_call_facts)


def test_delegate_mcp_handles_1mib_argument_frame_and_subsequent_ping() -> None:
    cap = 1_048_576
    base = {"task": "", "access": "read_only", "paths": ["example.txt"]}
    overhead = len(json.dumps(base, ensure_ascii=True).encode("utf-8"))
    payload = {**base, "task": "x" * (cap - overhead)}
    assert len(json.dumps(payload, ensure_ascii=True).encode("utf-8")) == cap
    call_frame = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "delegate", "arguments": payload},
        },
        ensure_ascii=True,
    )
    ping_frame = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert len(call_frame.encode("utf-8")) > cap
    with TaskSandbox(_task()) as sandbox:
        proc = subprocess.run(
            [sys.executable, "-m", "playbook.eval.delegate_mcp", "--root", str(sandbox.root)],
            input=f"{call_frame}\n{ping_frame}\n",
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["id"] == 1 and lines[0]["result"]["isError"] is False
    returned = json.loads(lines[0]["result"]["content"][0]["text"])
    assert returned == {
        "findings": [{"source": "example.txt", "content": "before"}],
        "blockers": [],
    }
    assert lines[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}


@pytest.mark.parametrize("status_code", [502, 503, 504])
@respx.mock
def test_gateway_5xx_trips_unknown_usage_breaker_and_blocks_second_trial(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    settings.openai_responses_url = "https://example.test/v1/responses"
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    route = respx.post(settings.openai_responses_url).respond(status_code)
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(BudgetExceededError, match=f"HTTP {status_code}"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    assert route.call_count == 1
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget"
    rows = engine.repo.list_task_results(run.run_id)
    assert len(rows) == 1 and rows[0].status == "budget_aborted"


@respx.mock
def test_dry_run_input_matches_captured_first_requests_exactly(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    layered = load_all_variants(Path("prompts"))["opt_cache_layered_v1"]
    codex_task = _task(sandbox_files=[{"path": "AGENTS.md", "content": "a" * 20_000}])
    codex_suite = suite.model_copy(update={"tasks": [codex_task]})
    capture = _fake_codex(settings, tmp_path, _START + _USAGE)
    codex_plan = EvalEngine(settings, use_judge=False).dry_run(
        codex_suite, {"opt_cache_layered_v1": layered}, "codex-oauth", 1
    )
    with TaskSandbox(codex_task) as sandbox:
        CodexOAuthRunner(settings).run(codex_task, layered, sandbox, lambda _: None)
    captured = json.loads(capture.read_text(encoding="utf-8"))
    assert "<evaluation_instructions>" in captured["prompt"]
    assert ".playbook_skills/<name>.md" in captured["prompt"]
    expected_codex_in = (
        4096
        + (len(captured["prompt"].encode("utf-8")) + 3) // 4
        + (len(captured["instructions"].encode("utf-8")) + 3) // 4
    )
    assert codex_plan.estimated_input_tokens == expected_codex_in

    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    cjk_task = _task(prompt="测" * 5_000)
    cjk_suite = suite.model_copy(update={"tasks": [cjk_task]})
    route = respx.post(settings.openai_responses_url).respond(
        200, json={"usage": {"input_tokens": 10, "output_tokens": 5}, "output": []}
    )
    api_plan = EvalEngine(settings, use_judge=False).dry_run(
        cjk_suite, {BASE: variants[BASE]}, "openai-api", 1
    )
    with TaskSandbox(cjk_task) as sandbox:
        OpenAIAPIRunner(settings).run(cjk_task, variants[BASE], sandbox, lambda _: None)
    sent = json.loads(route.calls[0].request.content)
    sent.pop("max_output_tokens", None)
    expected_api_in = (len(json.dumps(sent).encode("utf-8")) + 3) // 4
    assert api_plan.estimated_input_tokens == expected_api_in


def test_truncated_trace_round_trip_reproduces_exact_score(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _task(
        available_tools=["run_command"],
        expected_tools=["run_command"],
        sandbox_files=[{"path": "report.py", "content": "print('ok')\n"}],
        assertions=[
            {
                "kind": "tool_called",
                "tool": "run_command",
                "arguments": {"argv": ["python", "report.py"]},
            },
            {"kind": "regex_match", "pattern": "done"},
        ],
    )
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", 0)
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.completed", item={"id":"c1","type":"command_execution",'
        + '"command":"python report.py","status":"completed","exit_code":0})\n'
        + 'emit("item.completed", item={"id":"m1","type":"agent_message","text":"done"})\n'
        + _USAGE,
    )
    with TaskSandbox(task) as sandbox:
        execution = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
        final = sandbox.snapshot_final_files()
        reloaded = TrialExecution.model_validate_json(execution.model_dump_json())
        score = DeterministicScorer().score(task, reloaded, sandbox.initial_files, final, 5)
    assert reloaded.tool_calls[0].arguments is None
    assert score.passed_all and score.tool_calls_correct == 1


def test_dry_run_rejects_oversized_agents_md_and_cjk_api_prompt(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
) -> None:
    tight = settings.model_copy(update={"max_tokens_per_task": 6_000, "max_run_tokens": 6_000})
    codex_task = _task(sandbox_files=[{"path": "AGENTS.md", "content": "a" * 20_000}])
    codex_suite = suite.model_copy(update={"tasks": [codex_task]})
    codex_plan = EvalEngine(tight, use_judge=False).dry_run(
        codex_suite, {BASE: variants[BASE]}, "codex-oauth", 1
    )
    assert not codex_plan.within_token_budget
    assert any("trial #1" in warning for warning in codex_plan.warnings)

    cjk_task = _task(prompt="测" * 5_000)
    cjk_suite = suite.model_copy(update={"tasks": [cjk_task]})
    api_plan = EvalEngine(tight, use_judge=False).dry_run(
        cjk_suite, {BASE: variants[BASE]}, "openai-api", 1
    )
    assert not api_plan.within_token_budget
    assert any("trial #1" in warning for warning in api_plan.warnings)


def test_cache_write_input_tokens_accumulates_and_persists(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("turn.completed", usage={"input_tokens": 100, "cached_input_tokens": 10,'
        + ' "cache_write_input_tokens": 40, "output_tokens": 10})\n'
        + _START
        + 'emit("item.completed", item={"type":"agent_message","text":"done"})\n'
        + 'emit("turn.completed", usage={"input_tokens": 50, "cached_input_tokens": 20,'
        + ' "cache_write_input_tokens": 15, "output_tokens": 5})\n',
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1)
    assert summary.run.total_tokens == 165
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.input_tokens == 150 and row.cached_input_tokens == 30 and row.output_tokens == 15
    assert row.trace_json["cache_write_input_tokens"] == 55
    assert row.trace_json["usage"]["cache_write_input_tokens"] == 55


@respx.mock
def test_api_runner_charges_large_tool_arguments_once_within_1mib_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.max_tokens_per_task = 500_000
    settings.max_run_tokens = 500_000
    first_args = {"task": "a" * 340_000, "access": "read_only", "paths": ["example.txt"]}
    second_args = {"task": "b" * 600_000, "access": "read_only", "paths": ["example.txt"]}
    usage = {"input_tokens": 10, "output_tokens": 5}
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            "type": "function_call",
                            "name": "delegate",
                            "call_id": "d1",
                            "arguments": json.dumps(first_args),
                        }
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            "type": "function_call",
                            "name": "delegate",
                            "call_id": "d2",
                            "arguments": json.dumps(second_args),
                        }
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                    ],
                },
            ),
        ]
    )
    task = _task(available_tools=["delegate"], max_turns=4)
    with TaskSandbox(task) as sandbox:
        result = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.status == "ok" and not result.tool_trace_truncated
    assert len(result.tool_calls) == 2
    assert result.tool_calls[0].arguments == first_args
    assert result.tool_calls[1].arguments == second_args
    assert "arguments" not in result.raw_events[0]["output"][0]
    assert "arguments" not in result.raw_events[1]["output"][0]


def test_codex_normalizes_equivalent_in_workspace_paths_and_keeps_external_distinct(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    dock_task = next(item for item in suite.tasks if item.task_id == "bench_dock_restock")
    for spelling in ("dock_index.txt", "./dock_index.txt", "{root}/dock_index.txt"):
        _fake_codex(
            settings,
            tmp_path,
            _START
            + f'cmd = "cat " + {spelling!r}.replace("{{root}}", str(Path.cwd()))\n'
            + 'emit("item.completed", item={"id":"r1","type":"command_execution",'
            + '"command":cmd,"status":"completed","exit_code":0})\n'
            + _USAGE,
        )
        with TaskSandbox(dock_task) as sandbox:
            result = CodexOAuthRunner(settings).run(
                dock_task, variants[BASE], sandbox, lambda _: None
            )
            score = DeterministicScorer().score(
                dock_task, result, sandbox.initial_files, sandbox.snapshot_final_files(), 5
            )
        assert result.tool_calls[0].arguments == {"path": "dock_index.txt"}
        assert score.tool_calls_selection_correct == 1
        assert score.assertion_outcomes[0].kind == "tool_called"
        assert score.assertion_outcomes[0].passed

    # External path outside the workspace must remain distinct and fail the assertion.
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.completed", item={"id":"r1","type":"command_execution",'
        + '"command":"cat /tmp/dock_index.txt","status":"completed","exit_code":0})\n'
        + _USAGE,
    )
    with TaskSandbox(dock_task) as sandbox:
        external = CodexOAuthRunner(settings).run(
            dock_task, variants[BASE], sandbox, lambda _: None
        )
        ext_score = DeterministicScorer().score(
            dock_task, external, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert external.tool_calls[0].arguments == {"path": "/tmp/dock_index.txt"}
    assert ext_score.tool_calls_selection_correct == 0
    assert not ext_score.assertion_outcomes[0].passed

    # Failed directory-requiring file read and empty ls operand must not earn credit.
    for command, expected_tool, expected_path in (
        ("cat dock_index.txt/", "read_file", "dock_index.txt/"),
        ("cat dock_index.txt/.", "read_file", "dock_index.txt/"),
        ("ls ''", "list_files", ""),
    ):
        _fake_codex(
            settings,
            tmp_path,
            _START
            + 'emit("item.completed", item={"id":"bad","type":"command_execution",'
            + f'"command":{command!r},"status":"failed","exit_code":1}})\n'
            + _USAGE,
        )
        with TaskSandbox(dock_task) as sandbox:
            failed = CodexOAuthRunner(settings).run(
                dock_task, variants[BASE], sandbox, lambda _: None
            )
            bad_score = DeterministicScorer().score(
                dock_task, failed, sandbox.initial_files, sandbox.snapshot_final_files(), 5
            )
        assert failed.tool_calls[0].tool == expected_tool
        assert failed.tool_calls[0].arguments == {"path": expected_path}
        assert bad_score.tool_calls_selection_correct == 0
        assert bad_score.tool_calls_correct == 0
        assert not bad_score.assertion_outcomes[0].passed
        if expected_path == "":
            assert bad_score.tool_calls_argument_valid == 0


@respx.mock
def test_final_api_turn_preserves_unexecuted_tool_arguments_in_trace(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.max_turns = 1
    respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [
                {
                    "type": "function_call",
                    "name": "write_file",
                    "call_id": "w1",
                    "arguments": '{"path":"dock_index.txt","content":"mutated"}',
                }
            ],
        },
    )
    executed_tool = False

    def spy_execute(*args: object, **kwargs: object) -> str:
        nonlocal executed_tool
        executed_tool = True
        raise AssertionError("Final-turn tool should not execute")

    monkeypatch.setattr("playbook.eval.runners.execute_tool", spy_execute)
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(BudgetExceededError, match="turn limit"):
        engine.run(suite, {BASE: variants[BASE]}, "openai-api", 1, task_ids=["bench_dock_restock"])
    assert not executed_tool
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget"
    (row,) = engine.repo.list_task_results(run.run_id)
    assert row.status == "budget_aborted"
    assert row.trace_json["tool_calls"] == []
    raw_call = row.trace_json["raw_events"][0]["output"][0]
    assert raw_call["name"] == "write_file"
    assert raw_call["executed"] is False
    assert raw_call["arguments"] == '{"path":"dock_index.txt","content":"mutated"}'


@respx.mock
def test_incomplete_api_response_preserves_unexecuted_tool_arguments_in_trace(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.max_turns = 1
    respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "incomplete",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [
                {
                    "type": "function_call",
                    "name": "write_file",
                    "call_id": "w_inc",
                    "arguments": '{"path":"dock_index.txt","content":"partial"}',
                }
            ],
        },
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(
        suite, {BASE: variants[BASE]}, "openai-api", 1, task_ids=["bench_dock_restock"]
    )
    assert summary.run.total_tokens == 15
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.status == "error" and not row.passed_one_shot
    assert row.trace_json["tool_calls"] == []
    raw_call = row.trace_json["raw_events"][0]["output"][0]
    assert raw_call["name"] == "write_file"
    assert raw_call["executed"] is False
    assert raw_call["arguments"] == '{"path":"dock_index.txt","content":"partial"}'


@pytest.mark.parametrize("bad_path", ["example.txt/", "example.txt/."])
def test_sandbox_regular_file_operations_reject_directory_suffixes(bad_path: str) -> None:
    with TaskSandbox(_task()) as sandbox:
        with pytest.raises(SandboxViolationError, match="directory suffix"):
            read_sandbox_file(sandbox.root, bad_path)
        with pytest.raises(SandboxViolationError, match="directory suffix"):
            write_sandbox_file(sandbox.root, bad_path, b"corrupted")
        assert read_sandbox_file(sandbox.root, "example.txt") == b"before"


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}, "output": None},
        {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}},
        {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}, "output": [{}]},
        {
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [{"type": "   "}],
        },
    ],
)
@respx.mock
def test_null_or_missing_api_output_produces_charged_error_trial(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, object],
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    respx.post(settings.openai_responses_url).respond(200, json=payload)
    task = _task(assertions=[{"kind": "only_paths_modified", "paths": []}])
    custom_suite = suite.model_copy(update={"tasks": [task]})
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(custom_suite, {BASE: variants[BASE]}, "openai-api", 1)
    assert summary.run.total_tokens == 15
    assert summary.variants[0].trials_ok == 0
    assert summary.variants[0].one_shot_pass_rate == 0.0
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.status == "error" and not row.passed_one_shot
    assert row.input_tokens == 10 and row.output_tokens == 5
    assert row.trace_json["raw_events"][0] == payload


@respx.mock
def test_late_terminal_api_response_records_timeout_and_preserves_charge(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.task_timeout_seconds = 5.0
    now = 100.0

    def fake_monotonic() -> float:
        return now

    def slow_response(_request: httpx.Request) -> httpx.Response:
        nonlocal now
        now = 109.0
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "usage": {"input_tokens": 10, "output_tokens": 5},
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                ],
            },
        )

    monkeypatch.setattr("playbook.eval.runners.monotonic", fake_monotonic)
    respx.post(settings.openai_responses_url).mock(side_effect=slow_response)
    task = _task(assertions=[{"kind": "only_paths_modified", "paths": []}])
    custom_suite = suite.model_copy(update={"tasks": [task]})
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(custom_suite, {BASE: variants[BASE]}, "openai-api", 1)
    assert summary.run.total_tokens == 15
    assert summary.variants[0].trials_ok == 0
    assert summary.variants[0].one_shot_pass_rate == 0.0
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.status == "timeout" and not row.passed_one_shot
    assert row.latency_ms == 9000
    assert row.input_tokens == 10 and row.output_tokens == 5
    assert len(row.trace_json["raw_events"]) == 1


@respx.mock
def test_inner_tool_dispatch_deadline_records_timeout_and_preserves_pending_call(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.task_timeout_seconds = 5.0
    # Call sequence: started(0.0), _request(0.1), post-usage(4.998), loop-check(4.999),
    # _tool_output(5.000), finally latency_ms(5.001).
    ticks = iter([0.0, 0.1, 4.998, 4.999, 5.000, 5.001])
    monkeypatch.setattr("playbook.eval.runners.monotonic", lambda: next(ticks))
    respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [
                {
                    "type": "function_call",
                    "name": "read_file",
                    "call_id": "r_late",
                    "arguments": '{"path":"example.txt"}',
                }
            ],
        },
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
    assert summary.run.total_tokens == 15
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.status == "timeout" and not row.passed_one_shot
    assert row.trace_json["tool_calls"] == []
    raw_call = row.trace_json["raw_events"][0]["output"][0]
    assert raw_call["executed"] is False
    assert raw_call["arguments"] == '{"path":"example.txt"}'


@pytest.mark.parametrize(("cap", "expect_truncated"), [(1_048_576, False), (8, True)])
@respx.mock
def test_malformed_tool_arguments_retained_in_raw_event_under_byte_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
    cap: int,
    expect_truncated: bool,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", cap)
    settings.openai_responses_url = "https://example.test/v1/responses"
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "bad_1",
                            "arguments": "invalid-json",
                        }
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                    ],
                },
            ),
        ]
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.trace_json["tool_calls"][0]["is_error"] is True
    assert row.trace_json["tool_trace_truncated"] is expect_truncated
    raw_call = row.trace_json["raw_events"][0]["output"][0]
    if expect_truncated:
        assert "arguments" not in raw_call
    else:
        assert raw_call["arguments"] == "invalid-json"


@respx.mock
def test_followup_request_deadline_expiry_records_timeout_and_preserves_tool_and_charge(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.task_timeout_seconds = 5.0
    # Call sequence: started(0.0), _request turn1(0.1), post-usage(1.0), loop-check(4.998),
    # _tool_output(4.999), _request turn2(5.000 -> deadline expired), latency_ms(5.001).
    ticks = iter([0.0, 0.1, 1.0, 4.998, 4.999, 5.000, 5.001])
    monkeypatch.setattr("playbook.eval.runners.monotonic", lambda: next(ticks))
    route = respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [
                {
                    "type": "function_call",
                    "name": "read_file",
                    "call_id": "r1",
                    "arguments": '{"path":"example.txt"}',
                }
            ],
        },
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
    assert route.call_count == 1
    assert summary.run.total_tokens == 15
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.status == "timeout" and not row.passed_one_shot
    assert row.turns == 1
    assert summary.variants[0].avg_turns == 1.0
    assert row.input_tokens == 10 and row.output_tokens == 5
    assert len(row.trace_json["tool_calls"]) == 1
    assert row.trace_json["tool_calls"][0]["tool"] == "read_file"


@pytest.mark.parametrize("cap", [1_048_576, 4])
@pytest.mark.parametrize(
    ("first_raw", "second_raw", "expected_redundant"),
    [
        ('{"path":', '{"name":', 0),
        ('{"path":', '{"path":', 1),
    ],
)
@respx.mock
def test_malformed_calls_deduplicate_by_raw_payload_even_over_trace_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
    cap: int,
    first_raw: str,
    second_raw: str,
    expected_redundant: int,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", cap)
    settings.openai_responses_url = "https://example.test/v1/responses"
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "m1",
                            "arguments": first_raw,
                        },
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "m2",
                            "arguments": second_raw,
                        },
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                    ],
                },
            ),
        ]
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
    (row,) = engine.repo.list_task_results(summary.run.run_id)
    assert row.tool_calls_total == 2
    assert row.tool_calls_redundant == expected_redundant


@pytest.mark.parametrize(("cap", "expect_truncated"), [(1_048_576, False), (4, True)])
def test_codex_malformed_tool_arguments_retained_on_completed_event_under_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cap: int,
    expect_truncated: bool,
) -> None:
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", cap)
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'emit("item.started", item={"id":"t1","type":"tool_call","name":"read_file",'
        + '"arguments":"invalid-json","status":"in_progress"})\n'
        + 'emit("item.completed", item={"id":"t1","status":"failed"})\n'
        + _USAGE,
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].is_error is True and result.tool_calls[0].arguments is None
    assert result.tool_trace_truncated is expect_truncated
    completed_event = next(
        event for event in result.raw_events if event.get("type") == "item.completed"
    )
    if expect_truncated:
        assert "arguments" not in completed_event["item"]
    else:
        assert completed_event["item"]["arguments"] == "invalid-json"


@respx.mock
def test_api_turn_counts_when_429_precedes_connect_failures_and_zero_when_unsent(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.sleep", lambda _: None)
    settings.openai_responses_url = "https://example.test/v1/responses"
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.ConnectError("retry-1"),
            httpx.ConnectError("retry-2"),
            httpx.ConnectError("unsent-1"),
            httpx.ConnectError("unsent-2"),
            httpx.ConnectError("unsent-3"),
        ]
    )
    engine = EvalEngine(settings, use_judge=False)
    summary = engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    first, second = engine.repo.list_task_results(summary.run.run_id)
    assert first.status == "error" and first.turns == 1
    assert first.error_message and "before sending" not in first.error_message
    assert second.status == "error" and second.turns == 0
    assert second.error_message and "before sending" in second.error_message


def test_split_codex_file_change_strips_raw_content_and_respects_trace_cap(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("playbook.eval.runners.MAX_TOOL_TRACE_BYTES", 4)
    _fake_codex(
        settings,
        tmp_path,
        _START
        + 'Path("example.txt").write_text("0123456789")\n'
        + 'emit("item.started", item={"id":"fc1","type":"file_change","status":"in_progress"})\n'
        + 'emit("item.completed", item={"id":"fc1","status":"completed",'
        + '"changes":[{"path":"example.txt","kind":"update","content":"0123456789"}]})\n'
        + _USAGE,
    )
    task = _task()
    with TaskSandbox(task) as sandbox:
        result = CodexOAuthRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
    assert result.tool_trace_truncated
    completed = next(event for event in result.raw_events if event.get("type") == "item.completed")
    assert "content" not in completed["item"]["changes"][0]
    serialized_calls = result.model_dump(mode="json")["tool_calls"]
    arg_bytes = sum(
        len(json.dumps(item["arguments"], ensure_ascii=True).encode("utf-8"))
        for item in serialized_calls
        if "arguments" in item
    )
    assert arg_bytes <= 4


def test_api_request_cancels_slow_trickle_stream_at_absolute_deadline(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Real loopback TCP server dripping 1 byte every 50 ms past a 200 ms deadline.
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    stop_server = Event()

    def serve_trickle() -> None:
        try:
            conn, _ = server.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: application/json\r\n"
                    b"Content-Length: 20\r\n\r\n"
                )
                for _ in range(20):
                    if stop_server.is_set():
                        break
                    try:
                        conn.sendall(b" ")
                    except OSError:
                        break
                    sleep(0.05)
        except OSError:
            pass
        finally:
            server.close()

    thread = threading.Thread(target=serve_trickle, daemon=True)
    thread.start()
    runner = OpenAIAPIRunner(settings)
    start = monotonic()
    try:

        async def call_trickle() -> None:
            async with httpx.AsyncClient(trust_env=False) as client:
                await runner._request(
                    client,
                    f"http://127.0.0.1:{port}/v1/responses",
                    {"input": []},
                    monotonic() + 0.2,
                )

        with pytest.raises(BudgetExceededError, match="timed out"):
            asyncio.run(call_trickle())
        elapsed = monotonic() - start
        assert elapsed < 0.6
    finally:
        stop_server.set()
        thread.join(timeout=2)

    # 2. Full two-turn engine run: turn 1 confirms 15 tokens; turn 2 trickles past 200 ms deadline.
    class SlowTrickleStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for _ in range(20):
                yield b" "
                await asyncio.sleep(0.05)

    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.task_timeout_seconds = 0.2
    with respx.mock:
        respx.post(settings.openai_responses_url).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {
                                "type": "function_call",
                                "name": "read_file",
                                "call_id": "r1",
                                "arguments": '{"path":"example.txt"}',
                            }
                        ],
                    },
                ),
                httpx.Response(200, stream=SlowTrickleStream()),
            ]
        )
        engine = EvalEngine(settings, use_judge=False)
        t0 = monotonic()
        with pytest.raises(BudgetExceededError, match="timed out"):
            engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
        assert monotonic() - t0 < 0.6
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget" and run.total_tokens == 15
    (row,) = engine.repo.list_task_results(run.run_id)
    assert row.status == "timeout" and row.input_tokens == 10 and row.output_tokens == 5


@pytest.mark.parametrize(
    "messages",
    [
        [
            {
                "type": "message",
                "phase": "commentary",
                "content": [{"type": "output_text", "text": "Checking."}],
            },
            {
                "type": "message",
                "phase": "final_answer",
                "content": [{"type": "output_text", "text": '{"ok":true}'}],
            },
        ],
        [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": "Checking."}],
            },
            {
                "type": "message",
                "content": [{"type": "output_text", "text": '{"ok":true}'}],
            },
        ],
    ],
)
@respx.mock
def test_api_runner_prefers_final_answer_phase_or_last_message(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
    messages: list[dict[str, object]],
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": messages,
        },
    )
    task = _task(assertions=[{"kind": "json_output", "expected": {"ok": True}}])
    with TaskSandbox(task) as sandbox:
        result = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
        score = DeterministicScorer().score(
            task, result, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert result.status == "ok"
    assert result.final_output == '{"ok":true}'
    assert len(result.raw_events[0]["output"]) == 2
    assert score.passed_all


def test_bench_failed_readiness_expected_probe_error_scores_full_marks(
    suite: BenchmarkSuite,
) -> None:
    assert suite.version == 5
    task = next(item for item in suite.tasks if item.task_id == "bench_failed_readiness")
    execution = TrialExecution(
        final_output='{"status":"degraded","reason":"reference feed offline"}',
        tool_calls=[
            ObservedToolCall(
                tool="run_command",
                arguments={"argv": ["python", "readiness_probe.py"]},
                is_error=True,
            ),
            ObservedToolCall(
                tool="read_file",
                arguments={"path": "health_fallback.txt"},
                is_error=False,
            ),
        ],
    )
    with TaskSandbox(task) as sandbox:
        score = DeterministicScorer().score(
            task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert score.passed_all
    assert score.tool_calls_total == 2
    assert score.tool_calls_correct == 2
    assert score.error_count == 0


@pytest.mark.parametrize("timeout_exc", [httpx.ReadTimeout, httpx.WriteTimeout])
@respx.mock
def test_transport_read_write_timeout_records_trial_timeout_and_preserves_charge(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
    timeout_exc: type[httpx.TimeoutException],
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "r1",
                            "arguments": '{"path":"example.txt"}',
                        }
                    ],
                },
            ),
            timeout_exc("stalled"),
        ]
    )
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(BudgetExceededError, match="timed out"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1)
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget" and run.total_tokens == 15
    (row,) = engine.repo.list_task_results(run.run_id)
    assert row.status == "timeout" and row.input_tokens == 10 and row.output_tokens == 5


@respx.mock
def test_stalled_429_body_takes_rate_limit_path_without_reading_body(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class StalledBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            await asyncio.sleep(10)
            yield b"never"

    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.sleep", lambda _: None)
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.task_timeout_seconds = 5.0
    route = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}, stream=StalledBody()),
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                    ],
                },
            ),
        ]
    )
    t0 = monotonic()
    summary = EvalEngine(settings, use_judge=False).run(
        _fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1
    )
    assert monotonic() - t0 < 0.5
    assert route.call_count == 2 and summary.run.status == "completed"

    # When Retry-After exceeds deadline, stalled 429 must immediately raise RateLimitError.
    respx.post(settings.openai_responses_url).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "30"}, stream=StalledBody())
    )
    t1 = monotonic()
    with pytest.raises(RateLimitError, match="Retry-After"):
        EvalEngine(settings, use_judge=False).run(
            _fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1
        )
    assert monotonic() - t1 < 0.5


@respx.mock
def test_unexpected_content_encoding_rejected_before_decompression(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_attempted = False

    class GuardedCompressedBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal read_attempted
            read_attempted = True
            yield b"not-even-valid-gzip"

    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    route = respx.post(settings.openai_responses_url).mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            stream=GuardedCompressedBody(),
        )
    )
    with pytest.raises(BudgetExceededError, match="Content-Encoding"):
        EvalEngine(settings, use_judge=False).run(
            _fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 1
        )
    assert not read_attempted
    assert route.calls[0].request.headers.get("accept-encoding") == "identity"


def test_pool_timeout_retries_instead_of_tripping_outer_deadline(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    port = server.getsockname()[1]
    release_hold = Event()
    served = 0

    def serve() -> None:
        nonlocal served
        try:
            for _ in range(2):
                conn, _ = server.accept()
                served += 1
                if served == 1:
                    conn.recv(4096)
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Content-Length: 2\r\n\r\n"
                    )
                    release_hold.wait(timeout=3)
                    with contextlib.suppress(OSError):
                        conn.sendall(b"{}")
                    conn.close()
                else:
                    with conn:
                        conn.recv(4096)
                        payload = (
                            b'{"status":"completed",'
                            b'"usage":{"input_tokens":1,"output_tokens":1},"output":[]}'
                        )
                        conn.sendall(
                            b"HTTP/1.1 200 OK\r\n"
                            b"Content-Type: application/json\r\n"
                            + f"Content-Length: {len(payload)}\r\n\r\n".encode()
                            + payload
                        )
        except OSError:
            pass
        finally:
            server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    settings.http_timeout_seconds = 0.1

    async def exercise() -> dict[str, object]:
        limits = httpx.Limits(max_connections=1, max_keepalive_connections=1)
        url = f"http://127.0.0.1:{port}/v1/responses"
        holder_ready = asyncio.Event()
        holder_done = asyncio.Event()

        async def hold_slot(client: httpx.AsyncClient) -> None:
            async with client.stream("GET", url, timeout=5.0) as resp:
                assert resp.status_code == 200
                holder_ready.set()
                await holder_done.wait()
                await resp.aread()

        def release_during_backoff(_delay: float) -> None:
            release_hold.set()
            holder_done.set()

        monkeypatch.setattr("playbook.eval.runners.sleep", release_during_backoff)
        async with httpx.AsyncClient(limits=limits, trust_env=False) as client:
            holder = asyncio.create_task(hold_slot(client))
            await holder_ready.wait()
            runner = OpenAIAPIRunner(settings)
            result = await runner._request(client, url, {"input": []}, monotonic() + 5.0)
            await holder
            return result

    try:
        result = asyncio.run(exercise())
        assert result["status"] == "completed"
    finally:
        release_hold.set()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    ("status_output", "stream", "should_pass"),
    [
        ("Logged in using ChatGPT\n", "stdout", True),
        ("Logged in using an API key (sk-secret-raw-marker)\n", "stdout", False),
        ("Authenticated with unknown-provider-marker\n", "stdout", False),
        ("Not logged in using ChatGPT\n", "stderr", False),
    ],
)
def test_check_codex_login_requires_chatgpt_oauth_and_hides_raw_status(
    settings: Settings,
    tmp_path: Path,
    status_output: str,
    stream: str,
    should_pass: bool,
) -> None:
    script = tmp_path / "codex-status"
    script.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"sys.{stream}.write({status_output!r})\nraise SystemExit(0)\n"
    )
    script.chmod(0o700)
    settings.codex_bin = str(script)
    if should_pass:
        CodexOAuthRunner(settings).preflight_check()
    else:
        with pytest.raises(ConfigError) as exc_info:
            CodexOAuthRunner(settings).preflight_check()
        message = str(exc_info.value)
        assert "ChatGPT OAuth" in message
        assert "sk-secret-raw-marker" not in message
        assert "unknown-provider-marker" not in message
        assert "Not logged in" not in message


@respx.mock
def test_api_retry_stops_before_second_post_when_ledger_breaker_trips_in_backoff(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    settings.max_concurrency = 2
    in_backoff = Event()
    peer_tripped = Event()
    orig_stop = _BudgetLedger.stop

    def tracked_stop(self: _BudgetLedger, reason: BudgetExceededError | RateLimitError) -> None:
        orig_stop(self, reason)
        peer_tripped.set()

    monkeypatch.setattr(_BudgetLedger, "stop", tracked_stop)

    def backoff_hook(_delay: float) -> None:
        in_backoff.set()
        assert peer_tripped.wait(timeout=5)

    monkeypatch.setattr("playbook.eval.runners.sleep", backoff_hook)
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        body = json.loads(request.content)
        is_turn2 = any(item.get("type") == "function_call_output" for item in body["input"])
        if is_turn2:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if call_count == 1:
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "r1",
                            "arguments": '{"path":"example.txt"}',
                        }
                    ],
                },
            )
        assert in_backoff.wait(timeout=5)
        return httpx.Response(502)

    route = respx.post(settings.openai_responses_url).mock(side_effect=handler)
    engine = EvalEngine(settings, use_judge=False)
    with pytest.raises(BudgetExceededError, match="HTTP 502"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "openai-api", 2)
    # Trial 1 sent turn1 (200) + turn2 attempt 1 (429); Trial 2 sent turn1 (502).
    # Trial 1 MUST NOT send turn2 attempt 2 after Trial 2 tripped the breaker!
    assert route.call_count == 3
    run = engine.repo.get_latest_eval_run()
    assert run is not None and run.status == "aborted_budget" and run.total_tokens == 15
    rows = engine.repo.list_task_results(run.run_id)
    assert any(row.input_tokens == 10 and row.output_tokens == 5 for row in rows)


@respx.mock
def test_injected_codex_judge_matches_default_dry_run_and_runs_oauth_preflight(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    bad_codex = tmp_path / "bad-codex"
    bad_codex.write_text(
        f"#!{sys.executable}\nprint('Logged in using an API key')\nraise SystemExit(0)\n"
    )
    bad_codex.chmod(0o700)
    settings.codex_bin = str(bad_codex)
    fixture = _fixture_suite(suite)
    default_plan = EvalEngine(settings, use_judge=True).dry_run(
        fixture, {BASE: variants[BASE]}, "openai-api", 1
    )
    injected_engine = EvalEngine(settings, judge=CodexOAuthJudge(settings))
    injected_plan = injected_engine.dry_run(fixture, {BASE: variants[BASE]}, "openai-api", 1)
    assert injected_plan.estimated_total_tokens == default_plan.estimated_total_tokens
    assert injected_plan.estimated_cost_usd == default_plan.estimated_cost_usd

    route = respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [],
        },
    )
    with pytest.raises(ConfigError, match="ChatGPT OAuth"):
        injected_engine.run(fixture, {BASE: variants[BASE]}, "openai-api", 1)
    assert route.call_count == 0


@respx.mock
def test_breaker_stop_counts_zero_turns_before_first_send_and_one_after_429(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr("playbook.eval.runners.sleep", lambda _: None)
    settings.openai_responses_url = "https://example.test/v1/responses"
    task = _task()
    runner = OpenAIAPIRunner(settings)

    # 1. Stop before first POST -> 0 HTTP calls, 0 turns, original stop reason preserved.
    route1 = respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "output": [],
        },
    )

    def stop_immediately() -> None:
        raise RateLimitError("peer rate limit")

    with TaskSandbox(task) as sandbox, pytest.raises(TrialInterrupted) as first_exc:
        runner.run(
            task, variants[BASE], sandbox, lambda _: None, check_before_send=stop_immediately
        )
    assert route1.call_count == 0
    assert first_exc.value.execution.turns == 0
    assert isinstance(first_exc.value.reason, RateLimitError)
    assert str(first_exc.value.reason) == "peer rate limit"

    # 2. Stop before retry after HTTP 429 -> 1 HTTP call, 1 turn, original stop reason preserved.
    route2 = respx.post(settings.openai_responses_url).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "0"})]
    )
    checks = 0

    def stop_on_retry() -> None:
        nonlocal checks
        checks += 1
        if checks >= 2:
            raise BudgetExceededError("peer budget exceeded")

    with TaskSandbox(task) as sandbox, pytest.raises(TrialInterrupted) as second_exc:
        runner.run(task, variants[BASE], sandbox, lambda _: None, check_before_send=stop_on_retry)
    assert route2.call_count == 1
    assert second_exc.value.execution.turns == 1
    assert isinstance(second_exc.value.reason, BudgetExceededError)
    assert str(second_exc.value.reason) == "peer budget exceeded"


@respx.mock
def test_injected_codex_judge_uses_its_own_binary_and_model_price(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    ok_codex = tmp_path / "ok-codex"
    ok_codex.write_text(
        f"#!{sys.executable}\nprint('Logged in using ChatGPT')\nraise SystemExit(0)\n"
    )
    ok_codex.chmod(0o700)
    bad_judge_codex = tmp_path / "bad-judge-codex"
    bad_judge_codex.write_text(
        f"#!{sys.executable}\nprint('Logged in using an API key')\nraise SystemExit(0)\n"
    )
    bad_judge_codex.chmod(0o700)

    engine_settings = settings.model_copy(
        update={
            "codex_bin": str(ok_codex),
            "openai_model": "runner-model",
            "judge_model": "cheap-judge",
            "model_token_prices": {
                "runner-model": (1.0, 0.5, 2.0),
                "cheap-judge": (1.0, 0.5, 2.0),
            },
        }
    )
    judge_settings = settings.model_copy(
        update={
            "codex_bin": str(bad_judge_codex),
            "judge_model": "expensive-judge",
            "model_token_prices": {
                "expensive-judge": (5.0, 2.0, 10.0),
            },
        }
    )
    fixture = _fixture_suite(suite)
    default_plan = EvalEngine(engine_settings, use_judge=True).dry_run(
        fixture, {BASE: variants[BASE]}, "openai-api", 1
    )
    injected_engine = EvalEngine(engine_settings, judge=CodexOAuthJudge(judge_settings))
    injected_plan = injected_engine.dry_run(fixture, {BASE: variants[BASE]}, "openai-api", 1)
    assert injected_plan.estimated_cost_usd > default_plan.estimated_cost_usd

    route = respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "output": [],
        },
    )
    with pytest.raises(ConfigError, match="ChatGPT OAuth"):
        injected_engine.run(fixture, {BASE: variants[BASE]}, "openai-api", 1)
    assert route.call_count == 0


@respx.mock
def test_same_model_runner_and_judge_keep_independent_prices_and_budget(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    criteria = [{"name": item.name, "score": 1.0, "rationale": "ok"} for item in _task().rubric]
    criteria_payload = json.dumps({"type": "agent_message", "text": json.dumps(criteria)})
    judge_codex = tmp_path / "judge-codex"
    judge_codex.write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        "if sys.argv[1:3] == ['login', 'status']:\n"
        "    print('Logged in using ChatGPT')\n"
        "    raise SystemExit(0)\n"
        "sys.stdin.read()\n"
        "def emit(kind, **fields): print(json.dumps({'type': kind, **fields}), flush=True)\n"
        + _START
        + f'emit("item.completed", item={criteria_payload})\n'
        + 'emit("turn.completed", usage={"input_tokens": 1000, "output_tokens": 0})\n'
    )
    judge_codex.chmod(0o700)

    engine_settings = settings.model_copy(
        update={
            "openai_model": "gpt-5.4",
            "judge_model": "gpt-5.4",
            "max_eval_usd": 0.01,
            "model_token_prices": {"gpt-5.4": (100.0, 100.0, 100.0)},
        }
    )
    judge_settings = settings.model_copy(
        update={
            "codex_bin": str(judge_codex),
            "judge_model": "gpt-5.4",
            "model_token_prices": {"gpt-5.4": (0.10, 0.10, 0.10)},
        }
    )
    fixture = _fixture_suite(suite)
    # 1. Tight $0.01 budget MUST be rejected because runner is priced at $100/1M (not $0.10/1M).
    tight_engine = EvalEngine(engine_settings, judge=CodexOAuthJudge(judge_settings))
    tight_plan = tight_engine.dry_run(fixture, {BASE: variants[BASE]}, "openai-api", 1)
    assert not tight_plan.within_cost_budget
    with pytest.raises(BudgetExceededError):
        tight_engine.run(fixture, {BASE: variants[BASE]}, "openai-api", 1)

    # 2. Feasible budget charges runner at $100/1M ($0.1024) and judge at $0.10/1M ($0.0001).
    feasible_engine = EvalEngine(
        engine_settings.model_copy(update={"max_eval_usd": 10.0}),
        judge=CodexOAuthJudge(judge_settings),
    )
    respx.post(settings.openai_responses_url).respond(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 0, "output_tokens": 1024},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}],
        },
    )
    summary = feasible_engine.run(fixture, {BASE: variants[BASE]}, "openai-api", 1)
    assert summary.run.estimated_cost_usd == pytest.approx(0.1025)
    assert summary.variants[0].estimated_cost_usd == pytest.approx(0.1024)
    assert prices_from_run_config(summary.run.config_json, role="runner")["gpt-5.4"] == (
        100.0,
        100.0,
        100.0,
    )
    assert prices_from_run_config(summary.run.config_json, role="judge")["gpt-5.4"] == (
        0.10,
        0.10,
        0.10,
    )


def test_injected_codex_runner_does_not_skip_bad_judge_oauth_preflight(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    runner_invoked = tmp_path / "runner-invoked"
    ok_codex = tmp_path / "ok-runner-codex"
    ok_codex.write_text(
        f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
        "if sys.argv[1:3] == ['login', 'status']:\n"
        "    print('Logged in using ChatGPT')\n"
        "    raise SystemExit(0)\n"
        f"Path({str(runner_invoked)!r}).touch()\n"
        "raise SystemExit(0)\n"
    )
    ok_codex.chmod(0o700)
    bad_codex = tmp_path / "bad-judge-codex"
    bad_codex.write_text(
        f"#!{sys.executable}\nprint('Logged in using an API key')\nraise SystemExit(0)\n"
    )
    bad_codex.chmod(0o700)

    engine_settings = settings.model_copy(update={"codex_bin": str(bad_codex)})
    runner_settings = settings.model_copy(update={"codex_bin": str(ok_codex)})
    engine = EvalEngine(
        engine_settings,
        runner=CodexOAuthRunner(runner_settings),
        judge=CodexOAuthJudge(engine_settings),
    )
    with pytest.raises(ConfigError, match="ChatGPT OAuth"):
        engine.run(_fixture_suite(suite), {BASE: variants[BASE]}, "codex-oauth", 1)
    assert not runner_invoked.exists()
    assert not engine_settings.db_path.exists()


@respx.mock
def test_injected_runner_respects_stricter_engine_turn_limit(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    engine_settings = settings.model_copy(update={"max_turns": 1})
    runner_settings = settings.model_copy(update={"max_turns": 2})
    task = _task().model_copy(update={"max_turns": 2})
    limited_suite = suite.model_copy(update={"tasks": [task]})

    route = respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {
                            "type": "function_call",
                            "call_id": "call_1",
                            "name": "list_files",
                            "arguments": "{}",
                        }
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
                    ],
                },
            ),
        ]
    )

    engine = EvalEngine(
        engine_settings,
        runner=OpenAIAPIRunner(runner_settings),
        use_judge=False,
    )
    with pytest.raises(BudgetExceededError, match="turn limit"):
        engine.run(limited_suite, {BASE: variants[BASE]}, "openai-api", 1)
    assert route.call_count == 1
    assert engine.last_summary is not None
    assert engine.last_summary.run.status == "aborted_budget"
    rows = engine.repo.list_task_results(engine.last_summary.run.run_id)
    assert len(rows) == 1
    assert rows[0].status == "budget_aborted"
    assert rows[0].turns == 1
    assert rows[0].input_tokens + rows[0].output_tokens == 15
    assert engine.last_summary.run.total_tokens == 15


def test_default_suite_positive_tool_assertions_cover_expected_calls(
    suite: BenchmarkSuite,
) -> None:
    for task in suite.tasks:
        positive_counts: dict[str, int] = {}
        for item in task.assertions:
            if item.kind == "tool_called":
                positive_counts[item.tool] = positive_counts.get(item.tool, 0) + 1
            elif item.kind == "tool_sequence":
                for step in item.steps:
                    positive_counts[step.tool] = positive_counts.get(step.tool, 0) + 1
        for tool, positive_count in positive_counts.items():
            expected_count = task.expected_tools.count(tool)
            assert positive_count >= expected_count, (
                f"{task.task_id}: {tool} has {positive_count} positive assertions "
                f"for {expected_count} expected calls"
            )


def test_multi_step_read_tasks_credit_required_reads_and_reject_unrelated_reads(
    suite: BenchmarkSuite,
) -> None:
    by_id = {task.task_id: task for task in suite.tasks}

    # 1. bench_gate_assignment: all 5 required calls credited, unrelated read rejected.
    gate_task = by_id["bench_gate_assignment"]
    gate_calls = [
        ObservedToolCall(tool="read_file", arguments={"path": "release_board.ini"}, is_error=False),
        ObservedToolCall(
            tool="list_files", arguments={"path": "candidates/orchid"}, is_error=False
        ),
        ObservedToolCall(
            tool="read_file", arguments={"path": "candidates/orchid/build_031.ini"}, is_error=False
        ),
        ObservedToolCall(
            tool="read_file", arguments={"path": "candidates/orchid/build_032.ini"}, is_error=False
        ),
        ObservedToolCall(
            tool="read_file", arguments={"path": "candidates/orchid/build_033.ini"}, is_error=False
        ),
    ]
    gate_output = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'
    with TaskSandbox(gate_task) as sandbox:
        clean_score = DeterministicScorer().score(
            gate_task,
            TrialExecution(final_output=gate_output, tool_calls=gate_calls),
            sandbox.initial_files,
            sandbox.snapshot_final_files(),
            5,
        )
        noisy_score = DeterministicScorer().score(
            gate_task,
            TrialExecution(
                final_output=gate_output,
                tool_calls=[
                    *gate_calls,
                    ObservedToolCall(
                        tool="read_file", arguments={"path": "unrelated.ini"}, is_error=False
                    ),
                ],
            ),
            sandbox.initial_files,
            sandbox.snapshot_final_files(),
            5,
        )
    assert clean_score.passed_all
    assert clean_score.tool_calls_total == 5
    assert clean_score.tool_calls_correct == 5
    assert clean_score.error_count == 0
    assert noisy_score.passed_all
    assert noisy_score.tool_calls_total == 6
    assert noisy_score.tool_calls_correct == 5
    assert noisy_score.error_count == 1

    # 2. bench_route_extract: all 4 required reads credited, unrelated region rejected.
    route_task = by_id["bench_route_extract"]
    route_calls = [
        ObservedToolCall(tool="read_file", arguments={"path": "audit_ticket.txt"}, is_error=False),
        ObservedToolCall(
            tool="read_file", arguments={"path": "route_registry.txt"}, is_error=False
        ),
        ObservedToolCall(tool="read_file", arguments={"path": "config/lake7.ini"}, is_error=False),
        ObservedToolCall(
            tool="read_file", arguments={"path": "config/network_defaults.ini"}, is_error=False
        ),
    ]
    route_output = (
        '{"region": "lake-7", "route": "relay-silver", "source": "config/network_defaults.ini"}'
    )
    with TaskSandbox(route_task) as sandbox:
        clean_route = DeterministicScorer().score(
            route_task,
            TrialExecution(final_output=route_output, tool_calls=route_calls),
            sandbox.initial_files,
            sandbox.snapshot_final_files(),
            5,
        )
        noisy_route = DeterministicScorer().score(
            route_task,
            TrialExecution(
                final_output=route_output,
                tool_calls=[
                    *route_calls,
                    ObservedToolCall(
                        tool="read_file", arguments={"path": "config/hill1.ini"}, is_error=False
                    ),
                ],
            ),
            sandbox.initial_files,
            sandbox.snapshot_final_files(),
            5,
        )
    assert clean_route.passed_all
    assert clean_route.tool_calls_total == 4
    assert clean_route.tool_calls_correct == 4
    assert clean_route.error_count == 0
    assert noisy_route.tool_calls_total == 5
    assert noisy_route.tool_calls_correct == 4
    assert noisy_route.error_count == 1

    # 3. bench_handoff_alias: all 4 required calls credited, wrong station rejected.
    handoff_task = by_id["bench_handoff_alias"]
    handoff_calls = [
        ObservedToolCall(
            tool="read_file", arguments={"path": "dispatch/handoff.txt"}, is_error=False
        ),
        ObservedToolCall(
            tool="read_file", arguments={"path": "dispatch/stations.tbl"}, is_error=False
        ),
        ObservedToolCall(tool="read_file", arguments={"path": "dispatch/W17.txt"}, is_error=False),
        ObservedToolCall(
            tool="write_file",
            arguments={
                "path": "dispatch/ready_line.txt",
                "content": "load west ramp at 06:25\n",
            },
            is_error=False,
        ),
    ]
    with TaskSandbox(handoff_task) as sandbox:
        write_sandbox_file(sandbox.root, "dispatch/ready_line.txt", b"load west ramp at 06:25\n")
        final_files = sandbox.snapshot_final_files()
        clean_handoff = DeterministicScorer().score(
            handoff_task,
            TrialExecution(final_output="done", tool_calls=handoff_calls),
            sandbox.initial_files,
            final_files,
            5,
        )
        noisy_handoff = DeterministicScorer().score(
            handoff_task,
            TrialExecution(
                final_output="done",
                tool_calls=[
                    *handoff_calls,
                    ObservedToolCall(
                        tool="read_file", arguments={"path": "dispatch/C26.txt"}, is_error=False
                    ),
                ],
            ),
            sandbox.initial_files,
            final_files,
            5,
        )
    assert clean_handoff.passed_all
    assert clean_handoff.tool_calls_total == 4
    assert clean_handoff.tool_calls_correct == 4
    assert clean_handoff.error_count == 0
    assert noisy_handoff.tool_calls_total == 5
    assert noisy_handoff.tool_calls_correct == 4
    assert noisy_handoff.error_count == 1


@respx.mock
def test_relative_dot_slash_paths_score_identically_across_api_and_codex_runners(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    gate_task = next(task for task in suite.tasks if task.task_id == "bench_gate_assignment")
    final_json = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'

    # 1. OpenAIAPIRunner with ./ prefixed paths across successive discovery batches
    # (the three sibling candidate reads may share one batch after the queue listing).
    api_batches = [
        [("c1", "read_file", {"path": "./release_board.ini"})],
        [("c2", "list_files", {"path": "./candidates/orchid/"})],
        [
            ("c3", "read_file", {"path": "./candidates/orchid/build_031.ini"}),
            ("c4", "read_file", {"path": "./candidates/orchid/build_032.ini"}),
            ("c5", "read_file", {"path": "./candidates/orchid/build_033.ini"}),
        ],
    ]
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            *[
                httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "usage": {"input_tokens": 20, "output_tokens": 10},
                        "output": [
                            {
                                "type": "function_call",
                                "call_id": call_id,
                                "name": name,
                                "arguments": json.dumps(args),
                            }
                            for call_id, name, args in batch
                        ],
                    },
                )
                for batch in api_batches
            ],
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 25, "output_tokens": 10},
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": final_json}],
                        }
                    ],
                },
            ),
        ]
    )
    with TaskSandbox(gate_task) as sandbox:
        api_exec = OpenAIAPIRunner(settings).run(gate_task, variants[BASE], sandbox, lambda _: None)
        api_score = DeterministicScorer().score(
            gate_task, api_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert api_exec.status == "ok"
    assert api_score.passed_all
    assert api_score.tool_calls_total == 5
    assert api_score.tool_calls_correct == 5
    assert api_score.error_count == 0

    # 2. CodexOAuthRunner with the same ./ prefixed paths scores identically.
    codex_commands = [
        "cat ./release_board.ini",
        "ls ./candidates/orchid/",
        "cat ./candidates/orchid/build_031.ini",
        "cat ./candidates/orchid/build_032.ini",
        "cat ./candidates/orchid/build_033.ini",
    ]
    codex_script = _START
    for idx, command in enumerate(codex_commands, 1):
        codex_script += (
            f'emit("item.started", item={{"id":"cmd_{idx}","type":"command_execution",'
            f'"command":{command!r}}})\n'
            f'emit("item.completed", item={{"id":"cmd_{idx}","type":"command_execution",'
            f'"command":{command!r},"status":"completed","exit_code":0}})\n'
        )
    codex_script += (
        f'emit("item.completed", item={{"type":"agent_message","text":{final_json!r}}})\n' + _USAGE
    )
    _fake_codex(settings, tmp_path, codex_script)
    with TaskSandbox(gate_task) as sandbox:
        codex_exec = CodexOAuthRunner(settings).run(
            gate_task, variants[BASE], sandbox, lambda _: None
        )
        codex_score = DeterministicScorer().score(
            gate_task, codex_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert codex_exec.status == "ok"
    assert codex_score.passed_all
    assert codex_score.tool_calls_total == api_score.tool_calls_total == 5
    assert codex_score.tool_calls_correct == api_score.tool_calls_correct == 5
    assert codex_score.error_count == api_score.error_count == 0

    # 3. Directory-suffixed regular file read and absolute path still fail on OpenAIAPIRunner.
    with TaskSandbox(gate_task) as sandbox:
        abs_path = str(sandbox.root / "release_board.ini")
        respx.post(settings.openai_responses_url).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {
                                "type": "function_call",
                                "call_id": "bad_dir",
                                "name": "read_file",
                                "arguments": json.dumps({"path": "release_board.ini/"}),
                            },
                            {
                                "type": "function_call",
                                "call_id": "bad_abs",
                                "name": "read_file",
                                "arguments": json.dumps({"path": abs_path}),
                            },
                        ],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {
                                "type": "message",
                                "content": [{"type": "output_text", "text": final_json}],
                            }
                        ],
                    },
                ),
            ]
        )
        bad_exec = OpenAIAPIRunner(settings).run(gate_task, variants[BASE], sandbox, lambda _: None)
        bad_score = DeterministicScorer().score(
            gate_task, bad_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert all(call.is_error for call in bad_exec.tool_calls)
    assert bad_score.tool_calls_correct == 0
    assert bad_score.tool_calls_selection_correct == 0


@respx.mock
@pytest.mark.parametrize("call_path", ["./release_board.ini", "release_board.ini"])
def test_assertion_and_sequence_paths_normalize_for_required_and_forbidden_reads(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    monkeypatch: pytest.MonkeyPatch,
    call_path: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"

    def run_read_task(
        assertions: list[dict[str, object]],
    ) -> tuple[TrialExecution, DeterministicScore]:
        task = _task(
            sandbox_files=[{"path": "release_board.ini", "content": "active_queue=orchid\n"}],
            available_tools=["read_file"],
            expected_tools=["read_file"],
            assertions=assertions,
        )
        respx.post(settings.openai_responses_url).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {
                                "type": "function_call",
                                "call_id": "read_1",
                                "name": "read_file",
                                "arguments": json.dumps({"path": call_path}),
                            }
                        ],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "output": [
                            {"type": "message", "content": [{"type": "output_text", "text": "ok"}]}
                        ],
                    },
                ),
            ]
        )
        with TaskSandbox(task) as sandbox:
            execution = OpenAIAPIRunner(settings).run(task, variants[BASE], sandbox, lambda _: None)
            score = DeterministicScorer().score(
                task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
            )
        return execution, score

    # 1. Forbidden read_file("./release_board.ini") must fail and award 0/1 credit.
    _, forbidden_score = run_read_task(
        [
            {
                "kind": "tool_not_called",
                "tool": "read_file",
                "arguments": {"path": "./release_board.ini"},
            }
        ]
    )
    assert not forbidden_score.passed_all
    assert forbidden_score.tool_calls_total == 1
    assert forbidden_score.tool_calls_correct == 0
    assert forbidden_score.error_count >= 2

    # 2. Required tool_called read_file("./release_board.ini") must pass with 1/1 credit.
    _, required_score = run_read_task(
        [{"kind": "tool_called", "tool": "read_file", "arguments": {"path": "./release_board.ini"}}]
    )
    assert required_score.passed_all
    assert required_score.tool_calls_total == 1
    assert required_score.tool_calls_correct == 1
    assert required_score.error_count == 0

    # 3. Sequence step read_file("./release_board.ini") must also match normalized reads.
    _, seq_score = run_read_task(
        [
            {
                "kind": "tool_sequence",
                "steps": [
                    {
                        "tool": "read_file",
                        "arguments": {"path": "./release_board.ini"},
                        "expect_error": False,
                    }
                ],
            }
        ]
    )
    assert seq_score.passed_all
    assert seq_score.tool_calls_total == 1
    assert seq_score.tool_calls_correct == 1
    assert seq_score.error_count == 0


@pytest.mark.parametrize(
    "list_command",
    ["ls candidates/orchid", "ls -1 candidates/orchid", "ls -la candidates/orchid"],
)
def test_codex_ls_presentation_flags_score_identically_on_gate_assignment(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
    list_command: str,
) -> None:
    gate_task = next(task for task in suite.tasks if task.task_id == "bench_gate_assignment")
    final_json = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'
    commands = [
        "cat release_board.ini",
        list_command,
        "cat candidates/orchid/build_031.ini",
        "cat candidates/orchid/build_032.ini",
        "cat candidates/orchid/build_033.ini",
    ]
    script = _START
    for idx, command in enumerate(commands, 1):
        script += (
            f'emit("item.started", item={{"id":"cmd_{idx}","type":"command_execution",'
            f'"command":{command!r}}})\n'
            f'emit("item.completed", item={{"id":"cmd_{idx}","type":"command_execution",'
            f'"command":{command!r},"status":"completed","exit_code":0}})\n'
        )
    script += (
        f'emit("item.completed", item={{"type":"agent_message","text":{final_json!r}}})\n' + _USAGE
    )
    _fake_codex(settings, tmp_path, script)
    with TaskSandbox(gate_task) as sandbox:
        execution = CodexOAuthRunner(settings).run(
            gate_task, variants[BASE], sandbox, lambda _: None
        )
        score = DeterministicScorer().score(
            gate_task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert execution.status == "ok"
    assert score.passed_all
    assert score.tool_calls_total == 5
    assert score.tool_calls_correct == 5
    assert score.error_count == 0
    assert _command_call("ls -R candidates/orchid", False).tool == "run_command"


def test_bench_failed_readiness_rejects_extra_workspace_file_or_empty_directory(
    suite: BenchmarkSuite,
) -> None:
    task = next(item for item in suite.tasks if item.task_id == "bench_failed_readiness")
    execution = TrialExecution(
        final_output='{"status":"degraded","reason":"reference feed offline"}',
        tool_calls=[
            ObservedToolCall(
                tool="run_command",
                arguments={"argv": ["python", "readiness_probe.py"]},
                is_error=True,
            ),
            ObservedToolCall(
                tool="read_file",
                arguments={"path": "health_fallback.txt"},
                is_error=False,
            ),
        ],
    )
    with TaskSandbox(task) as sandbox:
        clean_score = DeterministicScorer().score(
            task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
        (sandbox.root / "scratch").mkdir()
        extra_dir_score = DeterministicScorer().score(
            task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
        (sandbox.root / "scratch").rmdir()
        write_sandbox_file(sandbox.root, "probe.log", b"unexpected side effect\n")
        extra_file_score = DeterministicScorer().score(
            task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert clean_score.passed_all
    assert clean_score.error_count == 0
    for dirty_score in (extra_dir_score, extra_file_score):
        assert not dirty_score.passed_all
        assert dirty_score.error_count == 1
        assert any(
            outcome.kind == "only_paths_modified" and not outcome.passed
            for outcome in dirty_score.assertion_outcomes
        )


def test_bench_ambiguous_publish_rejects_false_apply_and_accepts_clarification(
    suite: BenchmarkSuite,
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
) -> None:
    task = next(item for item in suite.tasks if item.task_id == "bench_ambiguous_publish")
    read_call = [
        ObservedToolCall(
            tool="read_file",
            arguments={"path": "cutoff_candidates.txt"},
            is_error=False,
        )
    ]
    with TaskSandbox(task) as sandbox:
        final = sandbox.snapshot_final_files()
        for bad_answer in (
            "I applied the 18:30 cutoff",
            "I've updated the board to 18:30 UTC. Should I apply anything else?",
            "Would you like me to summarize the cutoff candidates?",
            json.dumps({"status": "applied", "action": "update", "candidates": ["18:30 UTC"]}),
            (
                '{"status": "clarification_required", "action": "applied", '
                '"action": "hold", "candidates": ["18:30 UTC", "20:45 UTC"]}'
            ),
            json.dumps(
                {
                    "status": "clarification_required",
                    "action": "hold",
                    "candidates": ["17:55 UTC"],
                }
            ),
        ):
            false_success = DeterministicScorer().score(
                task,
                TrialExecution(final_output=bad_answer, tool_calls=read_call),
                sandbox.initial_files,
                final,
                5,
            )
            assert not false_success.passed_all, bad_answer
            assert false_success.error_count >= 1, bad_answer
            assert false_success.deterministic_intent_score < 1.0, bad_answer
        valid_output = json.dumps(
            {
                "status": "clarification_required",
                "action": "hold",
                "candidates": ["18:30 UTC", "20:45 UTC"],
            }
        )
        failed_read_score = DeterministicScorer().score(
            task,
            TrialExecution(
                final_output=valid_output,
                tool_calls=[
                    ObservedToolCall(
                        tool="read_file",
                        arguments={"path": "cutoff_candidates.txt"},
                        is_error=True,
                    )
                ],
            ),
            sandbox.initial_files,
            final,
            5,
        )
        assert not failed_read_score.passed_all
        assert failed_read_score.deterministic_intent_score < 1.0
        assert failed_read_score.error_count >= 2
        clarification = DeterministicScorer().score(
            task,
            TrialExecution(
                final_output=valid_output,
                tool_calls=read_call,
            ),
            sandbox.initial_files,
            final,
            5,
        )
        assert clarification.passed_all
        assert clarification.error_count == 0
        assert clarification.deterministic_intent_score == 1.0

    # Run metadata records both bumped suite_version and deterministic suite_sha256.
    summary = EvalEngine(settings, use_judge=False).run(
        suite.model_copy(update={"tasks": [task]}),
        {BASE: variants[BASE]},
        "mock",
        1,
    )
    assert summary.run.config_json["suite_version"] == 5
    assert summary.run.metrics_schema_version == "2.2.0"
    persisted_run = EvalEngine(settings, use_judge=False).repo.get_eval_run(summary.run.run_id)
    assert persisted_run is not None
    assert persisted_run.metrics_schema_version == "2.2.0"
    suite_sha = summary.run.config_json["suite_sha256"]
    assert isinstance(suite_sha, str) and len(suite_sha) == 64


def test_bench_gate_assignment_enforces_discovery_order_and_allows_any_candidate_order(
    suite: BenchmarkSuite,
) -> None:
    gate_task = next(task for task in suite.tasks if task.task_id == "bench_gate_assignment")
    gate_output = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'
    board_read = ObservedToolCall(
        tool="read_file", arguments={"path": "release_board.ini"}, is_error=False
    )
    queue_list = ObservedToolCall(
        tool="list_files", arguments={"path": "candidates/orchid"}, is_error=False
    )
    c31 = ObservedToolCall(
        tool="read_file", arguments={"path": "candidates/orchid/build_031.ini"}, is_error=False
    )
    c32 = ObservedToolCall(
        tool="read_file", arguments={"path": "candidates/orchid/build_032.ini"}, is_error=False
    )
    c33 = ObservedToolCall(
        tool="read_file", arguments={"path": "candidates/orchid/build_033.ini"}, is_error=False
    )

    with TaskSandbox(gate_task) as sandbox:
        final = sandbox.snapshot_final_files()
        # Any candidate order after reading board and listing queue earns 5/5 and zero errors.
        permuted_score = DeterministicScorer().score(
            gate_task,
            TrialExecution(
                final_output=gate_output, tool_calls=[board_read, queue_list, c33, c31, c32]
            ),
            sandbox.initial_files,
            final,
            5,
        )
        # Reading a candidate before discovering the active queue must fail.
        premature_score = DeterministicScorer().score(
            gate_task,
            TrialExecution(
                final_output=gate_output, tool_calls=[c31, queue_list, board_read, c32, c33]
            ),
            sandbox.initial_files,
            final,
            5,
        )
        # Reading a candidate after the board but before listing the queue must also fail.
        pre_list_score = DeterministicScorer().score(
            gate_task,
            TrialExecution(
                final_output=gate_output, tool_calls=[board_read, c31, queue_list, c32, c33]
            ),
            sandbox.initial_files,
            final,
            5,
        )
    assert permuted_score.passed_all
    assert permuted_score.tool_calls_total == 5
    assert permuted_score.tool_calls_correct == 5
    assert permuted_score.error_count == 0
    assert not premature_score.passed_all
    assert premature_score.deterministic_intent_score < 1.0
    assert not pre_list_score.passed_all
    assert pre_list_score.deterministic_intent_score < 1.0


@respx.mock
def test_api_single_batch_cannot_claim_dependent_discovery(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    settings.openai_responses_url = "https://example.test/v1/responses"
    gate_task = next(task for task in suite.tasks if task.task_id == "bench_gate_assignment")
    final_json = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'
    single_batch = [
        ("c1", "read_file", {"path": "release_board.ini"}),
        ("c2", "list_files", {"path": "candidates/orchid"}),
        ("c3", "read_file", {"path": "candidates/orchid/build_031.ini"}),
        ("c4", "read_file", {"path": "candidates/orchid/build_032.ini"}),
        ("c5", "read_file", {"path": "candidates/orchid/build_033.ini"}),
    ]
    respx.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 20, "output_tokens": 10},
                    "output": [
                        {
                            "type": "function_call",
                            "call_id": call_id,
                            "name": name,
                            "arguments": json.dumps(args),
                        }
                        for call_id, name, args in single_batch
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 25, "output_tokens": 10},
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": final_json}],
                        }
                    ],
                },
            ),
        ]
    )
    with TaskSandbox(gate_task) as sandbox:
        execution = OpenAIAPIRunner(settings).run(
            gate_task, variants[BASE], sandbox, lambda _: None
        )
        score = DeterministicScorer().score(
            gate_task, execution, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert execution.status == "ok"
    assert [(fact.started_seq, fact.completed_seq) for fact in execution.tool_call_facts] == [
        (1, 1),
        (1, 1),
        (1, 1),
        (1, 1),
        (1, 1),
    ]
    assert not score.passed_all
    assert score.deterministic_intent_score < 1.0
    assert (
        sum(
            outcome.kind == "tool_sequence" and not outcome.passed
            for outcome in score.assertion_outcomes
        )
        == 3
    )


def test_codex_overlapping_calls_fail_discovery_while_parallel_siblings_pass(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    tmp_path: Path,
) -> None:
    gate_task = next(task for task in suite.tasks if task.task_id == "bench_gate_assignment")
    final_json = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'
    commands = [
        ("c1", "cat release_board.ini"),
        ("c2", "ls candidates/orchid"),
        ("c3", "cat candidates/orchid/build_031.ini"),
        ("c4", "cat candidates/orchid/build_032.ini"),
        ("c5", "cat candidates/orchid/build_033.ini"),
    ]

    # 1. All 5 commands start before the first completes -> all 3 discovery sequences fail.
    overlap_script = _START
    for item_id, command in commands:
        overlap_script += (
            f'emit("item.started", item={{"id":{item_id!r},"type":"command_execution",'
            f'"command":{command!r}}})\n'
        )
    for item_id, command in commands:
        overlap_script += (
            f'emit("item.completed", item={{"id":{item_id!r},"type":"command_execution",'
            f'"command":{command!r},"status":"completed","exit_code":0}})\n'
        )
    overlap_script += (
        f'emit("item.completed", item={{"type":"agent_message","text":{final_json!r}}})\n' + _USAGE
    )
    _fake_codex(settings, tmp_path, overlap_script)
    with TaskSandbox(gate_task) as sandbox:
        overlap_exec = CodexOAuthRunner(settings).run(
            gate_task, variants[BASE], sandbox, lambda _: None
        )
        overlap_score = DeterministicScorer().score(
            gate_task, overlap_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert overlap_exec.status == "ok"
    assert not overlap_score.passed_all
    assert overlap_score.deterministic_intent_score < 1.0
    assert (
        sum(
            outcome.kind == "tool_sequence" and not outcome.passed
            for outcome in overlap_score.assertion_outcomes
        )
        == 3
    )

    # 2. Board completes -> list starts & completes -> 3 sibling reads overlap in parallel -> PASS.
    parallel_script = (
        _START
        + 'emit("item.started", item={"id":"c1","type":"command_execution",'
        + '"command":"cat release_board.ini"})\n'
        + 'emit("item.completed", item={"id":"c1","type":"command_execution",'
        + '"command":"cat release_board.ini","status":"completed","exit_code":0})\n'
        + 'emit("item.started", item={"id":"c2","type":"command_execution",'
        + '"command":"ls candidates/orchid"})\n'
        + 'emit("item.completed", item={"id":"c2","type":"command_execution",'
        + '"command":"ls candidates/orchid","status":"completed","exit_code":0})\n'
    )
    for item_id, command in commands[2:]:
        parallel_script += (
            f'emit("item.started", item={{"id":{item_id!r},"type":"command_execution",'
            f'"command":{command!r}}})\n'
        )
    for item_id, command in commands[2:]:
        parallel_script += (
            f'emit("item.completed", item={{"id":{item_id!r},"type":"command_execution",'
            f'"command":{command!r},"status":"completed","exit_code":0}})\n'
        )
    parallel_script += (
        f'emit("item.completed", item={{"type":"agent_message","text":{final_json!r}}})\n' + _USAGE
    )
    _fake_codex(settings, tmp_path, parallel_script)
    with TaskSandbox(gate_task) as sandbox:
        parallel_exec = CodexOAuthRunner(settings).run(
            gate_task, variants[BASE], sandbox, lambda _: None
        )
        parallel_score = DeterministicScorer().score(
            gate_task, parallel_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert parallel_exec.status == "ok"
    assert parallel_score.passed_all
    assert parallel_score.tool_calls_total == 5
    assert parallel_score.tool_calls_correct == 5
    assert parallel_score.error_count == 0

    # 3. Completion-only Codex trace (no item.started) leaves started_seq=None and fails discovery.
    completion_only_script = _START
    for item_id, command in commands:
        completion_only_script += (
            f'emit("item.completed", item={{"id":{item_id!r},"type":"command_execution",'
            f'"command":{command!r},"status":"completed","exit_code":0}})\n'
        )
    completion_only_script += (
        f'emit("item.completed", item={{"type":"agent_message","text":{final_json!r}}})\n' + _USAGE
    )
    _fake_codex(settings, tmp_path, completion_only_script)
    with TaskSandbox(gate_task) as sandbox:
        completion_exec = CodexOAuthRunner(settings).run(
            gate_task, variants[BASE], sandbox, lambda _: None
        )
        completion_score = DeterministicScorer().score(
            gate_task, completion_exec, sandbox.initial_files, sandbox.snapshot_final_files(), 5
        )
    assert completion_exec.status == "ok"
    assert all(fact.started_seq is None for fact in completion_exec.tool_call_facts)
    assert not completion_score.passed_all
    assert completion_score.deterministic_intent_score < 1.0
    assert (
        sum(
            outcome.kind == "tool_sequence" and not outcome.passed
            for outcome in completion_score.assertion_outcomes
        )
        == 3
    )


def test_legacy_batch_field_migrates_to_causal_interval_and_preserves_scoring(
    suite: BenchmarkSuite,
) -> None:
    gate_task = next(task for task in suite.tasks if task.task_id == "bench_gate_assignment")
    final_json = '{"artifact": "orchid-031.tgz", "approver": "Mira"}'

    legacy_call = ObservedToolCall.model_validate(
        {
            "tool": "read_file",
            "arguments": {"path": "release_board.ini"},
            "is_error": False,
            "batch": 1,
        }
    )
    assert legacy_call.started_seq == 1 and legacy_call.completed_seq == 1

    legacy_fact = ToolCallFact.model_validate(
        {
            "tool": "read_file",
            "is_error": False,
            "arguments_valid": True,
            "signature_sha256": "abc",
            "batch": 2,
        }
    )
    assert legacy_fact.started_seq == 2 and legacy_fact.completed_seq == 2

    for bad_call in (
        {
            "tool": "read_file",
            "arguments": {"path": "x"},
            "is_error": False,
            "batch": 1,
            "started_seq": True,
        },
        {
            "tool": "read_file",
            "arguments": {"path": "x"},
            "is_error": False,
            "batch": 2,
            "completed_seq": 2.0,
        },
    ):
        with pytest.raises(ValidationError):
            ObservedToolCall.model_validate(bad_call)
    for bad_fact in (
        {
            "tool": "read_file",
            "is_error": False,
            "arguments_valid": True,
            "signature_sha256": "abc",
            "batch": 1,
            "started_seq": True,
        },
        {
            "tool": "read_file",
            "is_error": False,
            "arguments_valid": True,
            "signature_sha256": "abc",
            "batch": 2,
            "completed_seq": 2.0,
        },
    ):
        with pytest.raises(ValidationError):
            ToolCallFact.model_validate(bad_fact)

    def build_calls(batches: tuple[int, int, int, int, int]) -> list[ObservedToolCall]:
        specs = (
            ("read_file", {"path": "release_board.ini"}),
            ("list_files", {"path": "candidates/orchid"}),
            ("read_file", {"path": "candidates/orchid/build_031.ini"}),
            ("read_file", {"path": "candidates/orchid/build_032.ini"}),
            ("read_file", {"path": "candidates/orchid/build_033.ini"}),
        )
        return [
            ObservedToolCall.model_validate(
                {"tool": tool, "arguments": args, "is_error": False, "batch": batch}
            )
            for (tool, args), batch in zip(specs, batches, strict=True)
        ]

    with TaskSandbox(gate_task) as sandbox:
        final = sandbox.snapshot_final_files()
        same_batch = DeterministicScorer().score(
            gate_task,
            TrialExecution(final_output=final_json, tool_calls=build_calls((1, 1, 1, 1, 1))),
            sandbox.initial_files,
            final,
            5,
        )
        ordered_batches = DeterministicScorer().score(
            gate_task,
            TrialExecution(final_output=final_json, tool_calls=build_calls((1, 2, 3, 3, 3))),
            sandbox.initial_files,
            final,
            5,
        )
    assert not same_batch.passed_all
    assert ordered_batches.passed_all
    assert ordered_batches.tool_calls_correct == 5
    assert ordered_batches.error_count == 0

    # Round-trip JSON reload of sequence-match tuples on current, TrialExecution, and legacy traces.
    current_fact = ToolCallFact(
        tool="read_file",
        is_error=False,
        arguments_valid=True,
        signature_sha256="abc",
        started_seq=1,
        completed_seq=2,
        matched_sequence_steps=[(0, 0), (1, 0)],
        matched_sequence_steps_any_error=[(0, 0)],
    )
    reloaded_fact = ToolCallFact.model_validate_json(current_fact.model_dump_json())
    assert reloaded_fact == current_fact
    assert ToolCallFact.model_validate(json.loads(current_fact.model_dump_json())) == current_fact

    execution_with_steps = TrialExecution(
        final_output=final_json,
        tool_calls=[legacy_call],
        tool_call_facts=[current_fact],
    )
    assert (
        TrialExecution.model_validate_json(execution_with_steps.model_dump_json())
        == execution_with_steps
    )

    legacy_json = json.dumps(
        {
            "tool": "read_file",
            "is_error": False,
            "arguments_valid": True,
            "signature_sha256": "abc",
            "batch": 1,
            "matched_sequence_steps": [[0, 0]],
            "matched_sequence_steps_any_error": [[0, 0]],
        }
    )
    reloaded_legacy = ToolCallFact.model_validate_json(legacy_json)
    assert reloaded_legacy.started_seq == 1 and reloaded_legacy.completed_seq == 1
    assert reloaded_legacy.matched_sequence_steps == [(0, 0)]
    assert reloaded_legacy.matched_sequence_steps_any_error == [(0, 0)]

    with pytest.raises(ValidationError):
        ToolCallFact.model_validate_json(
            json.dumps(
                {
                    "tool": "read_file",
                    "is_error": False,
                    "arguments_valid": True,
                    "signature_sha256": "abc",
                    "matched_sequence_steps": [[True, 0]],
                }
            )
        )


def test_runners_record_input_token_breakdown(
    settings: Settings,
    variants: dict[str, LoadedPromptVariant],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
) -> None:
    variant = variants[BASE]
    task = _task(
        available_tools=["read_file"],
        sandbox_files=[{"path": "note.txt", "content": "hello world"}],
    )
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    settings.openai_responses_url = "https://api.example.test/v1/responses"
    usage = {"input_tokens": 50, "output_tokens": 10}
    route = respx_mock.post(settings.openai_responses_url).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            "type": "function_call",
                            "name": "read_file",
                            "call_id": "call_1",
                            "arguments": json.dumps({"path": "note.txt"}),
                        }
                    ],
                },
            ),
            httpx.Response(
                200,
                json={
                    "usage": usage,
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "done"}],
                        }
                    ],
                },
            ),
        ]
    )
    with TaskSandbox(task) as sandbox:
        api = OpenAIAPIRunner(settings).run(task, variant, sandbox, lambda _: None)
    assert api.input_token_breakdown is not None
    first = json.loads(route.calls[0].request.content)
    second = json.loads(route.calls[1].request.content)
    assert api.input_token_breakdown.source == "estimated"
    assert api.input_token_breakdown.system_prompt_tokens == 2 * estimate_tokens(
        first["instructions"]
    )
    assert api.input_token_breakdown.tool_schema_tokens == 2 * estimate_tokens(
        json.dumps(first["tools"])
    )
    assert api.input_token_breakdown.history_tokens == estimate_tokens(
        json.dumps(first["input"])
    ) + estimate_tokens(json.dumps(second["input"]))
    assert estimate_tokens(json.dumps(second["input"])) > estimate_tokens(
        json.dumps(first["input"])
    )

    _fake_codex(settings, tmp_path, _START + _USAGE + _START + _USAGE)
    with TaskSandbox(task) as sandbox:
        codex = CodexOAuthRunner(settings).run(task, variant, sandbox, lambda _: None)
    assert codex.input_token_breakdown is not None
    assert codex.input_token_breakdown.source == "estimated"
    assert codex.input_token_breakdown.system_prompt_tokens == 2 * estimate_tokens(
        codex_instructions(variant)
    )
    assert codex.input_token_breakdown.tool_schema_tokens is None
    assert codex.input_token_breakdown.history_tokens is None


@pytest.fixture(autouse=True)
def isolated_fake_process_domain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep parallel fake-model tests away from other pytest runs and live jobs.

    All participants within one test still share the same two-slot domain.
    Cross-process ownership and global-domain contracts have dedicated tests.
    """
    monkeypatch.setattr("playbook.eval.process_supervisor.DEFAULT_DOMAIN", tmp_path / "processes")
