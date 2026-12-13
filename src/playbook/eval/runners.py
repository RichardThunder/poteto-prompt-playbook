"""Offline simulation, Codex JSONL streaming and OpenAI Responses adapters."""

import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic, sleep
from typing import Any, Protocol

import httpx
from pydantic import JsonValue, ValidationError

from playbook.analyze.extractor import _RATE_LIMIT, _codex_lines
from playbook.config import Settings
from playbook.eval.models import (
    EvalProvider,
    InputTokenBreakdown,
    ToolCallFact,
    TrialExecution,
    TrialUsage,
)
from playbook.eval.sandbox import (
    MAX_SNAPSHOT_FILE_BYTES,
    SandboxFileLimitError,
    TaskSandbox,
    python_runtime_paths,
    read_sandbox_file,
    write_sandbox_file,
)
from playbook.eval.tools import evaluate_tool_call, execute_tool, tool_definitions
from playbook.exceptions import (
    BudgetExceededError,
    ConfigError,
    EvalError,
    RateLimitError,
    SandboxViolationError,
)
from playbook.ingest.link_fetcher import _retry_delay
from playbook.prompts.datasets import (
    BenchmarkTask,
    ObservedToolCall,
    normalize_tool_arguments,
)
from playbook.prompts.loader import render_prompt
from playbook.prompts.models import LoadedPromptVariant

MAX_TOOL_TRACE_BYTES = 1_048_576
MAX_STREAM_LINE_BYTES = MAX_TOOL_TRACE_BYTES + 262_144
MAX_STREAM_TOTAL_BYTES = 8_388_608
MAX_RAW_EVENTS = 500
_CODEX_INPUT_OVERHEAD = 4096
_REAL_SLEEP = sleep


async def _wait_retry(delay: float) -> None:
    if sleep is _REAL_SLEEP:
        await asyncio.sleep(delay)
    else:
        hook = sleep
        hook(delay)


type CodexReservation = Callable[[int], AbstractContextManager[int]]
type RequestAllowance = Callable[[int, int], AbstractContextManager[int]]
type TurnCheck = Callable[[], None]
type UsageObserver = Callable[[TrialUsage], None]
type MockScenario = Callable[[BenchmarkTask, LoadedPromptVariant, TaskSandbox], TrialExecution]


class _PreTransmissionError(EvalError):
    """A request failed before the provider could charge token usage."""

    def __init__(self, message: str, *, reached_provider: bool = False) -> None:
        super().__init__(message)
        self.reached_provider = reached_provider


class _TrialDeadlineError(EvalError):
    """A trial exceeded its wall-clock deadline after usage was verified."""

    def __init__(self, message: str, *, reached_provider: bool = False) -> None:
        super().__init__(message)
        self.reached_provider = reached_provider


class _RequestTimeoutError(BudgetExceededError):
    """A transmitted API request exceeded the wall-clock deadline with unknown usage."""


class _BreakerStopped(Exception):
    """Carry an external breaker stop reason along with transmission state."""

    def __init__(
        self, reason: BudgetExceededError | RateLimitError, *, reached_provider: bool
    ) -> None:
        super().__init__(str(reason))
        self.reason = reason
        self.reached_provider = reached_provider


class _ToolTraceBudget:
    def __init__(self, execution: TrialExecution) -> None:
        self.execution = execution
        self.remaining = MAX_TOOL_TRACE_BYTES

    def retain(self, value: Any) -> bool:
        size = len(json.dumps(value, ensure_ascii=True).encode("utf-8"))
        if size > self.remaining:
            self.execution.tool_trace_truncated = True
            return False
        self.remaining -= size
        return True

    def compact_arguments(
        self, call: ObservedToolCall, signature_sha256: str
    ) -> dict[str, JsonValue] | None:
        """Retain call arguments strictly within the cumulative trace byte cap."""
        if call.arguments is None:
            return None
        if self.retain(call.arguments):
            return call.arguments
        candidates: list[dict[str, JsonValue]] = []
        path = call.arguments.get("path")
        if isinstance(path, str) and len(path) <= 256:
            candidates.append({"path": path, "_truncated": True, "_sha256": signature_sha256[:16]})
            candidates.append({"path": path})
        candidates.append({"_truncated": True, "_sha256": signature_sha256[:16]})
        for marker in candidates:
            if self.retain(marker):
                return marker
        return None

    def capture_fields(self, item: dict[str, Any], *fields: str) -> dict[str, Any]:
        return {
            key: value for key, value in item.items() if key not in fields or self.retain(value)
        }

    def capture_api_response(self, response: dict[str, Any]) -> None:
        output = response.get("output")
        if isinstance(output, list):
            response = {
                **response,
                "output": [
                    {key: value for key, value in item.items() if key != "arguments"}
                    if isinstance(item, dict) and item.get("type") == "function_call"
                    else item
                    for item in output
                ],
            }
        self.execution.raw_events.append(response)


class TrialInterrupted(EvalError):
    """Carry observed execution data through a circuit breaker."""

    def __init__(
        self, reason: BudgetExceededError | RateLimitError, execution: TrialExecution
    ) -> None:
        super().__init__(str(reason))
        self.reason = reason
        self.execution = execution
        execution.status = "timeout" if execution.status == "timeout" else "budget_aborted"
        execution.error_message = str(reason)


class LLMRunner(Protocol):
    @property
    def provider(self) -> EvalProvider: ...

    def preflight_check(self) -> None: ...

    def run(
        self,
        task: BenchmarkTask,
        variant: LoadedPromptVariant,
        sandbox: TaskSandbox,
        observe_usage: UsageObserver,
    ) -> TrialExecution: ...


def estimate_tokens(text: str) -> int:
    """Use the repository's UTF-8 byte estimator."""
    return (len(text.encode()) + 3) // 4


def system_instructions(variant: LoadedPromptVariant) -> str:
    parts = [render_prompt(variant)]
    if descriptions := variant.manifest.tool_descriptions_override:
        parts.append(
            "\n".join(
                [
                    "Tool descriptions",
                    *(f"- {key}: {value}" for key, value in sorted(descriptions.items())),
                ]
            )
        )
    if skills := variant.manifest.layered_skills:
        parts.append("Available layered skills (load on demand): " + ", ".join(sorted(skills)))
    return "\n\n".join(parts)


def mock_input_breakdown(task: BenchmarkTask, variant: LoadedPromptVariant) -> InputTokenBreakdown:
    """Estimate mock system prompt, tool schema, and initial history tokens."""
    tools = tool_definitions(
        task.available_tools,
        variant.manifest.tool_descriptions_override,
        variant.manifest.layered_skills,
    )
    return InputTokenBreakdown(
        source="estimated",
        system_prompt_tokens=estimate_tokens(system_instructions(variant)),
        tool_schema_tokens=estimate_tokens(json.dumps(tools)) if tools else 0,
        history_tokens=estimate_tokens(task.prompt),
    )


class MockLLMRunner:
    provider: EvalProvider = "mock"

    def __init__(self, scenario: MockScenario | None = None) -> None:
        self.scenario = scenario

    def preflight_check(self) -> None:
        """Mock execution requires no external services."""

    def run(
        self,
        task: BenchmarkTask,
        variant: LoadedPromptVariant,
        sandbox: TaskSandbox,
        observe_usage: UsageObserver,
    ) -> TrialExecution:
        """Simulate prompt-dependent usage without deriving answers from the grader."""
        if self.scenario is not None:
            execution = self.scenario(task, variant, sandbox)
        else:
            output = f"Mock response for {task.title}."
            breakdown = mock_input_breakdown(task, variant)
            input_tokens = (
                (breakdown.system_prompt_tokens or 0)
                + (breakdown.tool_schema_tokens or 0)
                + (breakdown.history_tokens or 0)
            )
            execution = TrialExecution(
                final_output=output,
                turns=1,
                latency_ms=1,
                usage=TrialUsage(
                    input_tokens=input_tokens,
                    output_tokens=estimate_tokens(output),
                ),
                input_token_breakdown=breakdown,
            )
        try:
            observe_usage(execution.usage)
        except (BudgetExceededError, RateLimitError) as exc:
            raise TrialInterrupted(exc, execution) from exc
        return execution


def _codex_environment() -> dict[str, str]:
    # Keep the official CLI home and login context while selecting its OAuth path.
    exclude = {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"}
    return {key: value for key, value in os.environ.items() if key not in exclude}


_CHATGPT_LOGIN_LINE = re.compile(r"^logged in using chatgpt$", re.IGNORECASE)
_API_KEY_LOGIN_STATUS = re.compile(r"\bapi[- ]key\b", re.IGNORECASE)


def check_codex_login(settings: Settings) -> None:
    """Check ChatGPT OAuth authentication through the official CLI."""
    try:
        result = subprocess.run(
            [settings.codex_bin, "login", "status"],
            capture_output=True,
            env=_codex_environment(),
            timeout=settings.http_timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ConfigError("Unable to check Codex CLI login.") from None
    if result.returncode:
        raise ConfigError("Codex CLI login required. Run codex login.")
    status_text = (result.stdout + b"\n" + result.stderr).decode("utf-8", errors="replace")
    lines = [line.strip() for line in status_text.splitlines() if line.strip()]
    if not any(
        _CHATGPT_LOGIN_LINE.fullmatch(line) for line in lines
    ) or _API_KEY_LOGIN_STATUS.search(status_text):
        raise ConfigError("Codex CLI must be authenticated with ChatGPT OAuth. Run codex login.")


def _codex_args(
    settings: Settings,
    root: Path,
    model: str,
    read_only: bool,
    effort: str | None,
    *,
    delegate: bool = False,
    worker_config: Path | None = None,
) -> list[str]:
    args = [
        settings.codex_bin,
        "exec",
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "-C",
        str(root),
        "-s",
        "read-only" if read_only else "workspace-write",
        "-m",
        model,
        "--disable",
        "apps",
        "--disable",
        "multi_agent",
        "--disable",
        "multi_agent_v2",
        "-c",
        'approval_policy="never"',
        "-c",
        'web_search="disabled"',
    ]
    if worker_config is not None:
        args.extend(
            [
                "-c",
                "mcp_servers.playbook_worker.command=" + json.dumps(sys.executable),
                "-c",
                "mcp_servers.playbook_worker.args="
                + json.dumps(["-m", "playbook.eval.worker_mcp", "--config", str(worker_config)]),
                "-c",
                'mcp_servers.playbook_worker.env.PYTHONSAFEPATH="1"',
                "-c",
                'mcp_servers.playbook_worker.tools.analyze_files.approval_mode="approve"',
                "-c",
                "mcp_servers.playbook_worker.tool_timeout_sec=180",
            ]
        )
    elif delegate and not read_only:
        args.extend(
            [
                "-c",
                "mcp_servers.playbook_delegate.command=" + json.dumps(sys.executable),
                "-c",
                "mcp_servers.playbook_delegate.args="
                + json.dumps(["-m", "playbook.eval.delegate_mcp", "--root", str(root)]),
                "-c",
                'mcp_servers.playbook_delegate.env.PYTHONSAFEPATH="1"',
                "-c",
                'mcp_servers.playbook_delegate.tools.delegate.approval_mode="approve"',
            ]
        )
    else:
        args.extend(["-c", "mcp_servers={}"])
    permissions = {
        ":minimal": "read",
        ":workspace_roots": "read" if read_only else "write",
        ":slash_tmp": "read",
        "/private/var/tmp": "read",
        ":tmpdir": "read" if read_only else "write",
    }
    runtime = python_runtime_paths() | {Path(sys.executable), Path(sys.prefix) / "pyvenv.cfg"}
    if not read_only:
        permissions.update({str(path): "read" for path in runtime})
    filesystem = ", ".join(
        f"{json.dumps(path)}={json.dumps(mode)}" for path, mode in sorted(permissions.items())
    )
    args.extend(
        [
            "-c",
            'default_permissions="playbook_eval"',
            "-c",
            "sandbox_workspace_write.exclude_tmpdir_env_var=true",
            "-c",
            "sandbox_workspace_write.exclude_slash_tmp=true",
            "-c",
            "permissions.playbook_eval.filesystem={" + filesystem + "}",
            "-c",
            "permissions.playbook_eval.network.enabled=false",
            "--enable",
            "skip_host_skill_discovery",
            "-c",
            "allow_login_shell=false",
        ]
    )
    if read_only:
        args.extend(
            [
                "--disable",
                "shell_tool",
                "--disable",
                "unified_exec",
            ]
        )
    else:
        path = f"{Path(sys.executable).parent}{os.pathsep}{os.defpath}"
        args.extend(
            [
                "-c",
                'shell_environment_policy.inherit="none"',
                "-c",
                "shell_environment_policy.set.PATH=" + json.dumps(path),
                "-c",
                "shell_environment_policy.set.HOME=" + json.dumps(str(root)),
            ]
        )
    if effort:
        args.extend(["-c", f'model_reasoning_effort="{effort}"'])
    return [*args, "-"]


_LS_PRESENTATION_SHORT_FLAGS = frozenset("1aAlFhtrS")
_LS_PRESENTATION_LONG_FLAGS = frozenset(
    {"--all", "--almost-all", "--classify", "--human-readable", "--reverse", "--color"}
)


def _command_call(command: str, is_error: bool) -> ObservedToolCall:
    try:
        argv = shlex.split(command)
        if (
            len(argv) == 3
            and argv[1] in {"-c", "-lc"}
            and Path(argv[0]).name in {"bash", "sh", "zsh"}
        ):
            argv = shlex.split(argv[-1])
    except ValueError:
        argv = []
    if argv and argv[0] in {"cat", "ls"}:
        command_name = argv[0]
        idx = 1
        end_of_options = False
        valid_options = True
        if command_name == "ls":
            while idx < len(argv):
                token = argv[idx]
                if token == "--":
                    end_of_options = True
                    idx += 1
                    break
                if token.startswith("--"):
                    if token.split("=", 1)[0] in _LS_PRESENTATION_LONG_FLAGS:
                        idx += 1
                        continue
                    valid_options = False
                    break
                if token.startswith("-") and len(token) > 1:
                    if set(token[1:]) <= _LS_PRESENTATION_SHORT_FLAGS:
                        idx += 1
                        continue
                    valid_options = False
                    break
                break
        elif argv[1:2] == ["--"]:
            end_of_options = True
            idx = 2
        paths = argv[idx:]
        if valid_options and command_name == "ls" and not paths:
            return ObservedToolCall(tool="list_files", arguments={"path": "."}, is_error=is_error)
        if (
            valid_options
            and len(paths) == 1
            and (end_of_options or not paths[0].startswith("-"))
            and (command_name != "cat" or paths[0] != "-")
        ):
            return ObservedToolCall(
                tool="read_file" if command_name == "cat" else "list_files",
                arguments={"path": paths[0]},
                is_error=is_error,
            )
    return ObservedToolCall(
        tool="run_command", arguments={"argv": [value for value in argv]}, is_error=is_error
    )


def _normalize_call_paths(
    call: ObservedToolCall, root: Path, *, allow_absolute: bool = True
) -> None:
    """Canonicalize equivalent workspace path spellings before scoring and trace hashing."""
    if call.arguments is not None:
        call.arguments = normalize_tool_arguments(
            call.tool, call.arguments, root=root, allow_absolute=allow_absolute
        )


def _record_codex_item(
    item: dict[str, Any],
    execution: TrialExecution,
    root: Path,
    skill_paths: Mapping[str, tuple[str, int]],
    trace: _ToolTraceBudget,
    task: BenchmarkTask | None,
    raw_item: dict[str, Any] | None = None,
    *,
    started_seq: int | None = None,
    completed_seq: int | None = None,
) -> list[tuple[ObservedToolCall, ToolCallFact]]:
    kind = item.get("type")
    error = item.get("status") in ("failed", "error") or item.get("error") is not None
    match kind:
        case "agent_message":
            if isinstance(item.get("text"), str):
                execution.final_output = item["text"]
        case "command_execution":
            call = _command_call(str(item.get("command", "")), error or item.get("exit_code") != 0)
            call.started_seq = started_seq
            call.completed_seq = completed_seq
            if call.tool in {"read_file", "list_files"} and call.arguments is not None:
                _normalize_call_paths(call, root, allow_absolute=True)
                normalized = str(call.arguments["path"])
                if call.tool == "read_file" and (skill := skill_paths.get(normalized)):
                    if not call.is_error:
                        name, chars = skill
                        execution.loaded_skills.append(
                            {"name": name, "turn": execution.turns, "chars": chars}
                        )
                    return []
            fact = evaluate_tool_call(call, task)
            call.arguments = trace.compact_arguments(call, fact.signature_sha256)
            return [(call, fact)]
        case "file_change":
            recorded: list[tuple[ObservedToolCall, ToolCallFact]] = []
            for change in item.get("changes", []):
                if not isinstance(change, dict) or not isinstance(change.get("path"), str):
                    continue
                path = Path(change["path"])
                if path.is_relative_to(root):
                    path = path.relative_to(root)
                arguments: dict[str, JsonValue] = {"path": path.as_posix()}
                if not error and change.get("kind") != "delete":
                    try:
                        arguments["content"] = read_sandbox_file(
                            root, path.as_posix(), max_file_bytes=MAX_SNAPSHOT_FILE_BYTES
                        ).decode()
                    except SandboxFileLimitError:
                        execution.tool_trace_truncated = True
                    except (OSError, UnicodeError, SandboxViolationError):
                        pass
                call = ObservedToolCall(
                    tool="write_file",
                    arguments=arguments,
                    is_error=error,
                    started_seq=started_seq,
                    completed_seq=completed_seq,
                )
                fact = evaluate_tool_call(call, task)
                call.arguments = trace.compact_arguments(call, fact.signature_sha256)
                recorded.append((call, fact))
            return recorded
        case "mcp_tool_call" | "tool_call":
            tool = item.get("tool") or item.get("name")
            arguments = item.get("arguments", {})
            if kind == "mcp_tool_call":
                if item.get("server") == "playbook_delegate" and tool == "delegate":
                    result = item.get("result")
                    error = error or (
                        isinstance(result, dict)
                        and (result.get("isError") is True or result.get("is_error") is True)
                    )
                elif tool == "delegate":
                    return []
            if isinstance(tool, str) and tool.strip():
                has_arguments = "arguments" in item
                raw_args = item.get("arguments")
                parsed_args = raw_args if isinstance(raw_args, dict) else None
                call = ObservedToolCall.model_validate(
                    {
                        "tool": tool,
                        "arguments": parsed_args,
                        "is_error": error,
                        "started_seq": started_seq,
                        "completed_seq": completed_seq,
                    }
                )
                if parsed_args is None:
                    fact = (
                        evaluate_tool_call(call, task, raw_arguments=raw_args)
                        if has_arguments
                        else evaluate_tool_call(call, task)
                    )
                    if has_arguments and raw_item is not None and trace.retain(raw_args):
                        raw_item["arguments"] = raw_args
                else:
                    _normalize_call_paths(call, root, allow_absolute=False)
                    fact = evaluate_tool_call(call, task)
                    call.arguments = trace.compact_arguments(call, fact.signature_sha256)
                return [(call, fact)]
    return []


def _codex_usage(payload: Any) -> TrialUsage:
    if not isinstance(payload, dict) or not {"input_tokens", "output_tokens"} <= payload.keys():
        raise BudgetExceededError("Codex did not report verifiable token usage.")
    try:
        return TrialUsage.model_validate(
            {key: payload[key] for key in TrialUsage.model_fields if key in payload}
        )
    except ValidationError:
        raise BudgetExceededError("Codex reported invalid token usage.") from None


def run_codex_stream(
    settings: Settings,
    root: Path,
    prompt: str,
    model: str,
    *,
    max_turns: int,
    observe_usage: UsageObserver,
    check_turn_start: TurnCheck | None = None,
    read_only: bool = False,
    effort: str | None = None,
    delegate: bool = False,
    isolated_environment: bool = False,
    skill_paths: Mapping[str, tuple[str, int]] | None = None,
    task: BenchmarkTask | None = None,
    system_prompt_tokens_per_turn: int | None = None,
    process_event: Callable[[str, int, int | None], None] | None = None,
    worker_config: Path | None = None,
    process_domain: Path | None = None,
    worker_process: bool = False,
    process_group: str = "standalone",
) -> TrialExecution:
    """Stream events and terminate the process group on budget or time violations."""
    execution = TrialExecution()
    trace = _ToolTraceBudget(execution)
    started = monotonic()
    deadline = started + settings.task_timeout_seconds
    turn_open = False
    completed = 0
    billed_turns = 0
    if system_prompt_tokens_per_turn is not None:
        execution.input_token_breakdown = InputTokenBreakdown(
            source="estimated",
            system_prompt_tokens=0,
            tool_schema_tokens=None,
            history_tokens=None,
        )
    pending: dict[str, dict[str, Any]] = {}
    item_start: dict[str, int] = {}
    tools: dict[str, list[tuple[ObservedToolCall, ToolCallFact]]] = {}
    item_order: dict[str, None] = {}
    if shutil.which(settings.codex_bin) is None:
        raise ConfigError("Unable to launch the Codex CLI.")
    root = root.resolve()
    private_tmp = Path(mkdtemp(prefix=".playbook-tmp-", dir=root))
    environment = _codex_environment()
    if isolated_environment:
        environment = {k: v for k, v in environment.items() if k in {"PATH", "HOME", "LANG"}}
    try:
        from playbook.eval.process_supervisor import DEFAULT_DOMAIN, launch

        child, control, model_pid = launch(
            # Set TMPDIR only in the exec-replaced model process. The supervisor
            # retains its short host socket directory and lifetime ownership.
            [
                sys.executable,
                "-c",
                "import os,sys; os.environ['TMPDIR']=sys.argv[1]; "
                "os.execvpe(sys.argv[2],sys.argv[2:],os.environ)",
                str(private_tmp),
                *_codex_args(
                    settings,
                    root,
                    model,
                    read_only,
                    effort,
                    delegate=delegate,
                    worker_config=worker_config,
                ),
            ],
            cwd=root,
            env=environment,
            domain=process_domain or DEFAULT_DOMAIN,
            worker=worker_process,
            timeout=settings.task_timeout_seconds,
            group=(
                str(Path(json.loads(worker_config.read_text())["ledger"]).resolve())
                + ":"
                + json.loads(worker_config.read_text())["parent_id"]
                if worker_config is not None
                else process_group
            ),
        )
    except OSError as exc:
        shutil.rmtree(private_tmp, ignore_errors=True)
        raise ConfigError(
            f"Unable to launch the Codex CLI. ({type(exc).__name__}, errno={exc.errno})"
        ) from None
    with child:
        try:
            if process_event is not None:
                process_event("started", model_pid, None)
            event_count = 0
            for stream, line in _codex_lines(
                child,
                prompt.encode(),
                deadline,
                max_line_bytes=MAX_STREAM_LINE_BYTES,
                max_total_bytes=MAX_STREAM_TOTAL_BYTES,
            ):
                if monotonic() >= deadline:
                    raise TimeoutError
                if stream == "stderr":
                    if _RATE_LIMIT.search(line.decode(errors="replace")):
                        raise RateLimitError("Codex rate limit reached.")
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(event, dict):
                    continue
                event_count += 1
                original_item = event.get("item")
                raw_event = dict(event)
                captured_item: dict[str, Any] | None = None
                if isinstance(original_item, dict):
                    captured_item = {
                        key: value
                        for key, value in original_item.items()
                        if key not in {"arguments", "command", "content"}
                    }
                    identity = str(original_item.get("id", event_count))
                    effective_type = original_item.get("type") or pending.get(identity, {}).get(
                        "type"
                    )
                    if effective_type == "file_change" and isinstance(
                        changes := original_item.get("changes"), list
                    ):
                        captured_item["changes"] = [
                            {k: v for k, v in change.items() if k != "content"}
                            if isinstance(change, dict)
                            else change
                            for change in changes
                        ]
                    raw_event["item"] = captured_item
                try:
                    match event.get("type"):
                        case "turn.started":
                            if check_turn_start is not None:
                                check_turn_start()
                            if not settings.m6_unlimited_budget and execution.usage.total >= min(
                                settings.max_tokens_per_task, settings.max_run_tokens
                            ):
                                raise BudgetExceededError(
                                    "Codex token limit reached before next turn."
                                )
                            execution.turns += 1
                            if execution.turns > max_turns:
                                raise BudgetExceededError("Codex turn limit reached.")
                            turn_open = True
                            execution.final_output = ""
                        case "turn.completed":
                            usage = _codex_usage(event.get("usage"))
                            execution.usage = execution.usage.add(usage)
                            billed_turns += 1
                            if system_prompt_tokens_per_turn is not None:
                                execution.input_token_breakdown = InputTokenBreakdown(
                                    source="estimated",
                                    system_prompt_tokens=billed_turns
                                    * system_prompt_tokens_per_turn,
                                    tool_schema_tokens=None,
                                    history_tokens=None,
                                )
                            observe_usage(usage)
                            if not settings.m6_unlimited_budget and execution.usage.total > min(
                                settings.max_tokens_per_task, settings.max_run_tokens
                            ):
                                raise BudgetExceededError("Codex token limit reached.")
                            turn_open = False
                            completed += 1
                            execution.turns = max(execution.turns, completed)
                            if execution.turns > max_turns:
                                raise BudgetExceededError("Codex turn limit reached.")
                        case "item.started" | "item.updated" | "item.completed":
                            if isinstance(original_item, dict):
                                identity = str(original_item.get("id", event_count))
                                item_order[identity] = None
                                if event["type"] == "item.started":
                                    item_start.setdefault(identity, event_count)
                                combined = pending.setdefault(identity, {})
                                combined.update(original_item)
                                if event["type"] == "item.completed":
                                    started_seq = item_start.pop(identity, None)
                                    tools[identity] = _record_codex_item(
                                        pending.pop(identity),
                                        execution,
                                        root,
                                        skill_paths or {},
                                        trace,
                                        task,
                                        captured_item,
                                        started_seq=started_seq,
                                        completed_seq=event_count,
                                    )
                        case "error" | "turn.failed":
                            if _RATE_LIMIT.search(line.decode(errors="replace")):
                                raise RateLimitError("Codex rate limit reached.")
                            execution.status = "error"
                            execution.error_message = "Codex reported an execution error."
                finally:
                    if len(execution.raw_events) < MAX_RAW_EVENTS:
                        execution.raw_events.append(raw_event)
                    else:
                        execution.raw_events_truncated = True
            code = child.wait(timeout=max(0, deadline - monotonic()))
            if turn_open or not completed:
                raise BudgetExceededError("Codex stopped before final token usage was verified.")
            if code:
                execution.status = "error"
                execution.error_message = f"Codex exited with status {code}."
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            execution.status = "timeout"
            raise TrialInterrupted(
                BudgetExceededError("Codex timed out. Final token usage may be incomplete."),
                execution,
            ) from exc
        except OSError as exc:
            raise TrialInterrupted(BudgetExceededError("Codex stream failed."), execution) from exc
        except (BudgetExceededError, RateLimitError) as exc:
            raise TrialInterrupted(exc, execution) from exc
        finally:
            os.close(control)
            child.wait()
            shutil.rmtree(private_tmp, ignore_errors=True)
            if process_event is not None:
                exit_file = (process_domain or DEFAULT_DOMAIN) / f"{model_pid}.exit"
                model_code = int(exit_file.read_text()) if exit_file.exists() else child.returncode
                process_event("exited", model_pid, model_code)
            execution.latency_ms = round((monotonic() - started) * 1000)
            ordered = [pair for key in item_order for pair in tools.get(key, [])]
            execution.tool_calls = [call for call, _ in ordered]
            execution.tool_call_facts = [fact for _, fact in ordered]
    return execution


def codex_instructions(variant: LoadedPromptVariant) -> str:
    """Build Codex workspace instructions, including the layered-skill loading hint."""
    instructions = system_instructions(variant)
    if variant.manifest.layered_skills:
        instructions += "\nWhen relevant, use cat to read only .playbook_skills/<name>.md."
    return instructions


def provider_instructions(provider: str, variant: LoadedPromptVariant) -> str:
    """Build the exact evaluated instructions sent for the given provider and variant."""
    if provider == "codex-oauth":
        return codex_instructions(variant)
    return system_instructions(variant)


def codex_request_parts(
    task: BenchmarkTask, variant: LoadedPromptVariant
) -> tuple[str, str | None, int]:
    """Build the exact Codex prompt, workspace AGENTS.md instructions, and input estimate."""
    instructions = codex_instructions(variant)
    sandbox_agents = next(
        (item.content for item in task.sandbox_files if item.path == "AGENTS.md"), None
    )
    if sandbox_agents is not None:
        prompt = (
            f"<evaluation_instructions>\n{instructions}\n</evaluation_instructions>\n\n"
            f"{task.prompt}"
        )
        workspace_agents: str | None = None
        agents_tokens = estimate_tokens(sandbox_agents)
    else:
        prompt = task.prompt
        workspace_agents = instructions
        agents_tokens = estimate_tokens(instructions)
    input_tokens = _CODEX_INPUT_OVERHEAD + estimate_tokens(prompt) + agents_tokens
    return prompt, workspace_agents, input_tokens


def codex_first_request_input_tokens(task: BenchmarkTask, variant: LoadedPromptVariant) -> int:
    """Calculate the first-request input token estimate used by CodexOAuthRunner."""
    _, _, input_tokens = codex_request_parts(task, variant)
    return input_tokens


def api_base_payload(
    settings: Settings, task: BenchmarkTask, variant: LoadedPromptVariant
) -> dict[str, Any]:
    """Build the invariant Responses API request payload for a task and variant."""
    payload: dict[str, Any] = {
        "model": settings.openai_model,
        "instructions": system_instructions(variant),
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "tools": tool_definitions(
            task.available_tools,
            variant.manifest.tool_descriptions_override,
            variant.manifest.layered_skills,
        ),
    }
    if effort := variant.manifest.reasoning_effort:
        payload["reasoning"] = {"effort": effort}
    return payload


def api_request_input_tokens(
    payload: Mapping[str, Any], history: Sequence[Mapping[str, Any]]
) -> int:
    """Estimate Responses API request input tokens from serialized payload and history."""
    return estimate_tokens(json.dumps({**payload, "input": list(history)}))


def api_first_request_input_tokens(
    settings: Settings, task: BenchmarkTask, variant: LoadedPromptVariant
) -> int:
    """Calculate the first-request input token estimate used by OpenAIAPIRunner."""
    return api_request_input_tokens(
        api_base_payload(settings, task, variant), [{"role": "user", "content": task.prompt}]
    )


class CodexOAuthRunner:
    provider: EvalProvider = "codex-oauth"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def preflight_check(self) -> None:
        check_codex_login(self.settings)

    def run(
        self,
        task: BenchmarkTask,
        variant: LoadedPromptVariant,
        sandbox: TaskSandbox,
        observe_usage: UsageObserver,
        *,
        reserve: CodexReservation | None = None,
        check_turn_start: TurnCheck | None = None,
    ) -> TrialExecution:
        prompt, workspace_agents, input_tokens = codex_request_parts(task, variant)
        skill_paths: dict[str, tuple[str, int]] = {}
        if skills := variant.manifest.layered_skills:
            if any(
                file == ".playbook_skills" or file.startswith(".playbook_skills/")
                for file in sandbox.initial_files
            ):
                raise EvalError("Task files conflict with the layered skill directory.")
            for name, body in skills.items():
                if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                    raise EvalError("Invalid layered skill filename.")
                path = f".playbook_skills/{name}.md"
                write_sandbox_file(sandbox.root, path, body.encode())
                skill_paths[path] = (name, len(body))
                sandbox.harness_injected_paths.update((".playbook_skills", path))
        if workspace_agents is not None:
            (sandbox.root / "AGENTS.md").write_text(workspace_agents, encoding="utf-8")
            sandbox.harness_injected_paths.add("AGENTS.md")
        with reserve(input_tokens) if reserve else nullcontext():
            return run_codex_stream(
                self.settings,
                sandbox.root,
                prompt,
                self.settings.openai_model,
                max_turns=min(task.max_turns, self.settings.max_turns),
                observe_usage=observe_usage,
                check_turn_start=check_turn_start,
                effort=variant.manifest.reasoning_effort,
                delegate="delegate" in task.available_tools,
                skill_paths=skill_paths,
                task=task,
                system_prompt_tokens_per_turn=estimate_tokens(codex_instructions(variant)),
            )


class OpenAIAPIRunner:
    provider: EvalProvider = "openai-api"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def preflight_check(self) -> None:
        self._configuration()

    def _configuration(self) -> tuple[str, str]:
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ConfigError("OPENAI_API_KEY is required for openai-api.")
        endpoint = self.settings.openai_responses_url
        if not endpoint or httpx.URL(endpoint).scheme != "https" or not httpx.URL(endpoint).host:
            raise ConfigError("Set PLAYBOOK_OPENAI_RESPONSES_URL to the HTTPS Responses endpoint.")
        return endpoint, key

    async def _post_once(
        self, client: httpx.AsyncClient, url: str, payload: dict[str, Any], op_timeout: float
    ) -> tuple[int, httpx.Headers, bytes]:
        async with client.stream(
            "POST",
            url,
            json=payload,
            headers={"Accept-Encoding": "identity"},
            timeout=op_timeout,
        ) as response:
            if not (200 <= response.status_code < 300):
                return response.status_code, response.headers, b""
            encoding = response.headers.get("Content-Encoding", "").strip().lower()
            if encoding and encoding != "identity":
                raise BudgetExceededError(
                    "Responses API returned unexpected Content-Encoding; "
                    "usage could not be verified."
                )
            chunks = bytearray()
            async for chunk in response.aiter_raw():
                if len(chunks) + len(chunk) > MAX_STREAM_TOTAL_BYTES:
                    raise BudgetExceededError("Responses API response body exceeded byte limit.")
                chunks.extend(chunk)
            return response.status_code, response.headers, bytes(chunks)

    async def _request(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        deadline: float,
        check_before_send: TurnCheck | None = None,
    ) -> dict[str, Any]:
        reached_provider = False
        for attempt in range(3):
            if check_before_send is not None:
                try:
                    check_before_send()
                except (BudgetExceededError, RateLimitError) as exc:
                    raise _BreakerStopped(exc, reached_provider=reached_provider) from None
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise _TrialDeadlineError(
                    "Responses API deadline expired during retry."
                    if reached_provider
                    else "Responses API deadline expired before sending.",
                    reached_provider=reached_provider,
                )
            op_timeout = min(remaining, self.settings.http_timeout_seconds)
            status_code: int | None = None
            headers: httpx.Headers | None = None
            body = b""
            try:
                status_code, headers, body = await asyncio.wait_for(
                    self._post_once(client, url, payload, op_timeout),
                    timeout=remaining,
                )
            except TimeoutError:
                raise _RequestTimeoutError(
                    "Responses API timed out before response completed; token usage is unknown."
                ) from None
            except (
                httpx.ConnectTimeout,
                httpx.ConnectError,
                httpx.PoolTimeout,
                httpx.ProxyError,
            ) as exc:
                if attempt == 2:
                    phase = "during retry" if reached_provider else "before sending"
                    raise _PreTransmissionError(
                        f"Responses API connection failed {phase} ({type(exc).__name__}).",
                        reached_provider=reached_provider,
                    ) from None
            except (httpx.ReadTimeout, httpx.WriteTimeout):
                raise _RequestTimeoutError(
                    "Responses API timed out after transmission; token usage is unknown."
                ) from None
            except httpx.UnsupportedProtocol as exc:
                raise _PreTransmissionError(
                    f"Responses API request could not be sent ({type(exc).__name__}).",
                    reached_provider=reached_provider,
                ) from None
            except httpx.RequestError:
                raise BudgetExceededError(
                    "Responses API failed after transmission; token usage is unknown."
                ) from None
            if status_code is not None:
                reached_provider = True
                if 200 <= status_code < 300:
                    try:
                        result = json.loads(body)
                    except (ValueError, UnicodeError):
                        raise BudgetExceededError(
                            "Responses API usage could not be verified."
                        ) from None
                    if isinstance(result, dict):
                        return result
                    raise BudgetExceededError("Responses API returned an invalid response.")
                if status_code >= 500:
                    raise BudgetExceededError(
                        f"Responses API returned HTTP {status_code}; token usage is unknown."
                    )
                if status_code != 429:
                    raise EvalError(f"Responses API returned HTTP {status_code}.")
                if attempt == 2:
                    raise RateLimitError("Responses API rate limit reached.")
            delay = _retry_delay(
                attempt, headers.get("Retry-After") if headers is not None else None
            )
            if monotonic() + delay >= deadline:
                if status_code == 429:
                    raise RateLimitError("Responses API Retry-After exceeds the trial deadline.")
                raise _TrialDeadlineError(
                    "Responses API retry exceeds the trial deadline.",
                    reached_provider=reached_provider,
                )
            await _wait_retry(delay)
        raise _PreTransmissionError(
            "Responses API retry attempts exhausted.", reached_provider=reached_provider
        )

    def run(
        self,
        task: BenchmarkTask,
        variant: LoadedPromptVariant,
        sandbox: TaskSandbox,
        observe_usage: UsageObserver,
        *,
        reserve: RequestAllowance | None = None,
        check_before_send: TurnCheck | None = None,
    ) -> TrialExecution:
        endpoint, key = self._configuration()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                self._run_async(
                    endpoint,
                    key,
                    task,
                    variant,
                    sandbox,
                    observe_usage,
                    reserve,
                    check_before_send,
                )
            )
        finally:
            loop.close()

    async def _run_async(
        self,
        endpoint: str,
        key: str,
        task: BenchmarkTask,
        variant: LoadedPromptVariant,
        sandbox: TaskSandbox,
        observe_usage: UsageObserver,
        reserve: RequestAllowance | None,
        check_before_send: TurnCheck | None = None,
    ) -> TrialExecution:
        execution = TrialExecution()
        trace = _ToolTraceBudget(execution)
        started = monotonic()
        deadline = started + self.settings.task_timeout_seconds
        history: list[dict[str, Any]] = [{"role": "user", "content": task.prompt}]
        payload = api_base_payload(self.settings, task, variant)
        turn_system_prompt = estimate_tokens(payload["instructions"])
        turn_tool_schema = estimate_tokens(json.dumps(payload["tools"])) if payload["tools"] else 0
        system_prompt_tokens = 0
        tool_schema_tokens = 0
        history_tokens = 0
        execution.input_token_breakdown = InputTokenBreakdown(
            source="estimated",
            system_prompt_tokens=0,
            tool_schema_tokens=0,
            history_tokens=0,
        )
        try:
            async with httpx.AsyncClient(
                headers={
                    "Authorization": f"Bearer {key}",
                    "Accept-Encoding": "identity",
                },
                trust_env=False,
            ) as client:
                for turn in range(min(task.max_turns, self.settings.max_turns)):
                    remaining = (
                        min(self.settings.max_tokens_per_task, self.settings.max_run_tokens)
                        - execution.usage.total
                    )
                    estimated_input = api_request_input_tokens(payload, history)
                    headroom = remaining - estimated_input
                    if headroom < 16:
                        raise BudgetExceededError(
                            "Responses API input leaves insufficient output budget."
                        )
                    pending_calls: list[tuple[dict[str, Any], dict[str, Any]]] = []
                    try:
                        with (
                            reserve(estimated_input, headroom)
                            if reserve
                            else nullcontext(headroom) as allowance
                        ):
                            try:
                                response = await self._request(
                                    client,
                                    endpoint,
                                    {**payload, "input": history, "max_output_tokens": allowance},
                                    deadline,
                                    check_before_send=check_before_send,
                                )
                            except _BreakerStopped as exc:
                                if exc.reached_provider:
                                    execution.turns = turn + 1
                                raise exc.reason from None
                            except (_PreTransmissionError, _TrialDeadlineError) as exc:
                                if exc.reached_provider:
                                    execution.turns = turn + 1
                                raise
                            except _RequestTimeoutError:
                                execution.status = "timeout"
                                execution.turns = turn + 1
                                raise
                            except Exception:
                                execution.turns = turn + 1
                                raise
                            execution.turns = turn + 1
                            trace.capture_api_response(response)
                            orig_output = response.get("output")
                            captured_output = execution.raw_events[-1].get("output")
                            if isinstance(orig_output, list) and isinstance(captured_output, list):
                                for orig_item, raw_item in zip(
                                    orig_output, captured_output, strict=False
                                ):
                                    if (
                                        isinstance(orig_item, dict)
                                        and isinstance(raw_item, dict)
                                        and orig_item.get("type") == "function_call"
                                    ):
                                        pending_calls.append((orig_item, raw_item))
                            raw = response.get("usage")
                            if not isinstance(raw, dict) or any(
                                raw.get(key) is not None and not isinstance(raw[key], dict)
                                for key in ("input_tokens_details", "output_tokens_details")
                            ):
                                raise BudgetExceededError(
                                    "Responses API usage could not be verified."
                                )
                            try:
                                input_details = raw.get("input_tokens_details") or {}
                                output_details = raw.get("output_tokens_details") or {}
                                cache_write = raw.get(
                                    "cache_write_input_tokens",
                                    input_details.get(
                                        "cache_write_tokens",
                                        input_details.get("cache_creation_tokens", 0),
                                    ),
                                )
                                usage = _codex_usage(
                                    {
                                        **raw,
                                        "cached_input_tokens": input_details.get(
                                            "cached_tokens", 0
                                        ),
                                        "cache_write_input_tokens": cache_write,
                                        "reasoning_output_tokens": output_details.get(
                                            "reasoning_tokens", 0
                                        ),
                                    }
                                )
                            except BudgetExceededError:
                                raise BudgetExceededError(
                                    "Responses API usage could not be verified."
                                ) from None
                            execution.usage = execution.usage.add(usage)
                            system_prompt_tokens += turn_system_prompt
                            tool_schema_tokens += turn_tool_schema
                            history_tokens += estimate_tokens(json.dumps(history))
                            execution.input_token_breakdown = InputTokenBreakdown(
                                source="estimated",
                                system_prompt_tokens=system_prompt_tokens,
                                tool_schema_tokens=tool_schema_tokens,
                                history_tokens=history_tokens,
                            )
                            observe_usage(usage)
                        if execution.usage.total > min(
                            self.settings.max_tokens_per_task, self.settings.max_run_tokens
                        ):
                            raise BudgetExceededError("Responses API token limit reached.")
                        if monotonic() >= deadline:
                            execution.status = "timeout"
                            execution.error_message = "Responses API trial deadline exceeded."
                            break
                        raw_output = response.get("output")
                        if not isinstance(raw_output, list) or any(
                            not isinstance(item, dict)
                            or not isinstance(item_type := item.get("type"), str)
                            or not item_type.strip()
                            for item in raw_output
                        ):
                            raise EvalError("Responses API returned malformed output.")
                        items = raw_output
                        messages = [item for item in items if item.get("type") == "message"]
                        message_texts: list[tuple[Any, str]] = []
                        for item in messages:
                            content = item.get("content")
                            if not isinstance(content, list):
                                raise EvalError("Responses API returned malformed message content.")
                            item_parts: list[str] = []
                            for part in content:
                                if not isinstance(part, dict):
                                    raise EvalError(
                                        "Responses API returned malformed message content."
                                    )
                                part_type = part.get("type")
                                if part_type == "output_text" and isinstance(part.get("text"), str):
                                    item_parts.append(part["text"])
                                elif part_type == "refusal" and isinstance(
                                    part.get("refusal"), str
                                ):
                                    item_parts.append(part["refusal"])
                                else:
                                    raise EvalError(
                                        "Responses API returned malformed message content."
                                    )
                            message_texts.append((item.get("phase"), "\n".join(item_parts)))
                        calls = [item for item in items if item.get("type") == "function_call"]
                        if any(
                            not isinstance(value := item.get(field), str) or not value.strip()
                            for item in calls
                            for field in ("call_id", "name")
                        ):
                            raise EvalError("Responses API returned malformed function call.")
                        if response.get("status", "completed") != "completed":
                            raise EvalError("Responses API returned an incomplete response.")
                        history.extend(items)
                        final_answers = [
                            text for phase, text in message_texts if phase == "final_answer"
                        ]
                        if final_answers:
                            execution.final_output = "\n".join(final_answers)
                        elif message_texts:
                            execution.final_output = message_texts[-1][1]
                        else:
                            execution.final_output = ""
                        if not calls:
                            break
                        if turn + 1 == min(task.max_turns, self.settings.max_turns):
                            raise BudgetExceededError("Responses API turn limit reached.")
                        for item in calls:
                            if monotonic() >= deadline:
                                raise _TrialDeadlineError("Responses API trial deadline exceeded.")
                            raw_item = next(
                                (raw_pair[1] for raw_pair in pending_calls if raw_pair[0] is item),
                                None,
                            )
                            skills = variant.manifest.layered_skills
                            if item.get("name") == "load_skill" and skills:
                                output = self._load_skill(item, skills, execution, trace, raw_item)
                            else:
                                output = self._tool_output(
                                    item,
                                    task,
                                    sandbox,
                                    trace,
                                    deadline,
                                    raw_item,
                                    batch=turn + 1,
                                )
                            pending_calls = [pair for pair in pending_calls if pair[0] is not item]
                            history.append(
                                {
                                    "type": "function_call_output",
                                    "call_id": item["call_id"],
                                    "output": output,
                                }
                            )
                    finally:
                        for orig_item, raw_item in pending_calls:
                            raw_item["executed"] = False
                            if "arguments" in orig_item and trace.retain(orig_item["arguments"]):
                                raw_item["arguments"] = orig_item["arguments"]
        except (BudgetExceededError, RateLimitError) as exc:
            raise TrialInterrupted(exc, execution) from exc
        except _TrialDeadlineError as exc:
            execution.status = "timeout"
            execution.error_message = str(exc)
        except EvalError as exc:
            execution.status = "error"
            execution.error_message = str(exc)
        finally:
            execution.latency_ms = round((monotonic() - started) * 1000)
        return execution

    @staticmethod
    def _retain_raw_arguments(
        item: dict[str, Any], raw_item: dict[str, Any] | None, trace: _ToolTraceBudget
    ) -> None:
        if raw_item is not None and "arguments" in item and trace.retain(item["arguments"]):
            raw_item["arguments"] = item["arguments"]

    @staticmethod
    def _load_skill(
        item: dict[str, Any],
        skills: Mapping[str, str],
        execution: TrialExecution,
        trace: _ToolTraceBudget,
        raw_item: dict[str, Any] | None = None,
    ) -> str:
        raw_args = item.get("arguments")
        try:
            args = json.loads(raw_args)  # type: ignore[arg-type]
        except (ValueError, TypeError):
            OpenAIAPIRunner._retain_raw_arguments(item, raw_item, trace)
            return "Tool failed: invalid skill arguments."
        if not isinstance(args, dict) or set(args) != {"name"}:
            OpenAIAPIRunner._retain_raw_arguments(item, raw_item, trace)
            return "Tool failed: invalid skill arguments."
        name = args["name"]
        if not isinstance(name, str) or name not in skills:
            OpenAIAPIRunner._retain_raw_arguments(item, raw_item, trace)
            return "Tool failed: unknown skill."
        body = skills[name]
        execution.loaded_skills.append({"name": name, "turn": execution.turns, "chars": len(body)})
        return body

    @staticmethod
    def _tool_output(
        item: dict[str, Any],
        task: BenchmarkTask,
        sandbox: TaskSandbox,
        trace: _ToolTraceBudget,
        deadline: float,
        raw_item: dict[str, Any] | None = None,
        *,
        batch: int | None = None,
    ) -> str:
        timeout = deadline - monotonic()
        if timeout <= 0:
            raise _TrialDeadlineError("Responses API trial deadline expired before tool execution.")
        tool = str(item.get("name") or "unknown")
        call = ObservedToolCall(tool=tool, is_error=False, started_seq=batch, completed_seq=batch)
        try:
            raw_args = item.get("arguments")
            if not isinstance(raw_args, str):
                raise ValueError("Tool arguments must be a JSON string.")
            call = ObservedToolCall(
                tool=tool,
                arguments=json.loads(raw_args),
                is_error=False,
                started_seq=batch,
                completed_seq=batch,
            )
            return execute_tool(call, task.available_tools, sandbox.root, timeout)
        except (ValueError, OSError, SandboxViolationError, subprocess.SubprocessError) as exc:
            call.is_error = True
            return f"Tool failed: {exc}"
        finally:
            if call.arguments is None:
                fact = evaluate_tool_call(call, task, raw_arguments=item.get("arguments"))
                OpenAIAPIRunner._retain_raw_arguments(item, raw_item, trace)
            else:
                _normalize_call_paths(call, sandbox.root, allow_absolute=False)
                fact = evaluate_tool_call(call, task)
                call.arguments = trace.compact_arguments(call, fact.signature_sha256)
            trace.execution.tool_calls.append(call)
            trace.execution.tool_call_facts.append(fact)
