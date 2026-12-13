"""Benchmark tool contracts and controlled API tool dispatch."""

import hashlib
import json
import subprocess
from collections.abc import Collection
from pathlib import Path
from typing import Any

from playbook.eval.models import ToolCallFact
from playbook.eval.sandbox import (
    MAX_SNAPSHOT_FILE_BYTES,
    MAX_SNAPSHOT_TOTAL_BYTES,
    list_sandbox_dir,
    read_sandbox_file,
    run_sandbox_command,
    write_sandbox_file,
)
from playbook.exceptions import SandboxViolationError
from playbook.prompts.datasets import (
    BenchmarkTask,
    ObservedToolCall,
    ToolCall,
    ToolSequence,
    ToolStep,
    normalize_tool_arguments,
)

_TOOL_FIELDS = {
    "list_files": {"path": "string"},
    "read_file": {"path": "string"},
    "write_file": {"path": "string", "content": "string"},
    "run_command": {"argv": "array"},
    "delegate": {"task": "string", "access": "string", "paths": "array"},
}
REGISTERED_TOOLS: frozenset[str] = frozenset(_TOOL_FIELDS)


def is_registered_tool(name: str) -> bool:
    """Return whether a tool name exists in the benchmark tool registry."""
    return name in REGISTERED_TOOLS


_UNSET: object = object()


def call_signature_sha256(call: ObservedToolCall, *, raw_arguments: object = _UNSET) -> str:
    """Compute a fixed-size duplicate-call digest from the original call."""
    if call.arguments is None and raw_arguments is not _UNSET:
        payload = json.dumps(
            ["raw", call.tool, type(raw_arguments).__name__, raw_arguments],
            sort_keys=True,
            ensure_ascii=True,
            default=repr,
        )
    else:
        normalized_args = (
            normalize_tool_arguments(call.tool, call.arguments)
            if call.arguments is not None
            else None
        )
        payload = json.dumps(
            ["parsed", call.tool, normalized_args], sort_keys=True, ensure_ascii=True
        )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def evaluate_tool_call(
    call: ObservedToolCall, task: BenchmarkTask | None, *, raw_arguments: object = _UNSET
) -> ToolCallFact:
    """Evaluate validity, signature, and task assertion matches before trace truncation."""
    matched_assertions: list[int] = []
    matched_steps: list[tuple[int, int]] = []
    matched_steps_any_error: list[tuple[int, int]] = []
    if task is not None:
        for assertion_index, item in enumerate(task.assertions):
            if isinstance(item, ToolCall):
                if ToolStep(tool=item.tool, arguments=item.arguments).matches(call):
                    matched_assertions.append(assertion_index)
            elif isinstance(item, ToolSequence):
                for step_index, step in enumerate(item.steps):
                    if step.matches(call):
                        matched_steps.append((assertion_index, step_index))
                    if step.model_copy(update={"expect_error": None}).matches(call):
                        matched_steps_any_error.append((assertion_index, step_index))
    return ToolCallFact(
        tool=call.tool,
        is_error=call.is_error,
        arguments_valid=arguments_valid(call),
        signature_sha256=call_signature_sha256(call, raw_arguments=raw_arguments),
        started_seq=call.started_seq,
        completed_seq=call.completed_seq,
        matched_assertions=matched_assertions,
        matched_sequence_steps=matched_steps,
        matched_sequence_steps_any_error=matched_steps_any_error,
    )


def tool_definitions(
    names: list[str], overrides: dict[str, str], skills: Collection[str] = ()
) -> list[dict[str, Any]]:
    """Build Responses API tool schemas for the registered task tools."""
    tools = [
        {
            "type": "function",
            "name": name,
            "description": overrides.get(name, name.replace("_", " ")),
            "parameters": {
                "type": "object",
                "properties": {
                    key: {
                        "type": kind,
                        **({"items": {"type": "string"}} if kind == "array" else {}),
                        **({"enum": ["read_only"]} if key == "access" else {}),
                    }
                    for key, kind in _TOOL_FIELDS[name].items()
                },
                "required": list(_TOOL_FIELDS[name]),
                "additionalProperties": False,
            },
            "strict": True,
        }
        for name in names
        if name in _TOOL_FIELDS
    ]
    if skills:
        tools.append(
            {
                "type": "function",
                "name": "load_skill",
                "description": "Load instructions for one relevant skill.",
                "parameters": {
                    "type": "object",
                    "properties": {"name": {"type": "string", "enum": sorted(skills)}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
                "strict": True,
            }
        )
    return tools


def arguments_valid(call: ObservedToolCall) -> bool:
    """Check arguments against a supported tool signature."""
    fields = _TOOL_FIELDS.get(call.tool)
    if fields is None or call.arguments is None:
        return False
    if set(call.arguments) != fields.keys():
        return False
    for name, kind in fields.items():
        value = call.arguments[name]
        if kind == "array":
            if not isinstance(value, list) or not value:
                return False
            if not all(isinstance(item, str) and item.strip() for item in value):
                return False
        elif not isinstance(value, str) or (name != "content" and not value.strip()):
            return False
    return not (call.tool == "delegate" and call.arguments["access"] != "read_only")


def execute_tool(call: ObservedToolCall, available: list[str], root: Path, timeout: float) -> str:
    """Execute fixed workspace operations or a scoped, deterministic read-only worker."""
    if call.tool not in available or not arguments_valid(call) or call.arguments is None:
        raise SandboxViolationError("Unavailable tool or invalid tool arguments.")
    args = call.arguments
    if call.tool == "run_command":
        raw = args["argv"]
        assert isinstance(raw, list)
        argv = [str(value) for value in raw]
        if Path(argv[0]).name not in {"python", "python3"} or "/" in argv[0]:
            raise SandboxViolationError("The command tool accepts python or python3.")
        code, stdout, stderr = run_sandbox_command(root, argv, timeout)
        if code:
            raise subprocess.SubprocessError(f"Command exited {code}: {stderr or stdout}")
        return stdout
    if call.tool == "delegate":
        paths = args["paths"]
        assert isinstance(paths, list)
        remaining = MAX_SNAPSHOT_TOTAL_BYTES
        findings = []
        for raw_path in paths:
            path = str(raw_path)
            content = read_sandbox_file(
                root, path, max_file_bytes=min(remaining, MAX_SNAPSHOT_FILE_BYTES)
            )
            remaining -= len(content)
            findings.append({"source": path, "content": content.decode()})
        return json.dumps({"findings": findings, "blockers": []})
    path = str(args["path"])
    if call.tool == "list_files":
        return json.dumps(list_sandbox_dir(root, path))
    if call.tool == "read_file":
        return read_sandbox_file(root, path).decode()
    if call.tool == "write_file":
        write_sandbox_file(root, path, str(args["content"]).encode())
        return "Saved."
    raise SandboxViolationError("Unknown tool.")
