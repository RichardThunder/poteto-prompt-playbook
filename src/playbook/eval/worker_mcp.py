"""Stdio MCP endpoint for the benchmark's scoped read-only delegate."""

import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from playbook.config import Settings
from playbook.eval.sandbox import read_sandbox_file
from playbook.eval.workers import ReadOnlyWorker, SharedBudget
from playbook.exceptions import PlaybookError

_MAX_MESSAGE_BYTES = 1_048_576 + 262_144


def _dispatch(method: str) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": "2024-11-05",
            "serverInfo": {"name": "playbook_delegate", "version": "1.0.0"},
            "capabilities": {"tools": {}},
        }
    if method == "tools/list":
        return {
            "tools": [
                {
                    "name": "analyze_files",
                    "description": "Ask an independent read-only model to analyze selected files.",
                    "inputSchema": WorkerRequest.model_json_schema(),
                }
            ]
        }
    return {}


class WorkerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(max_length=32)
    instruction: str = Field(max_length=65536)


class InputSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str
    sha256: str = Field(pattern="^[a-f0-9]{64}$")

    def verify(self, paths: list[str]) -> Path:
        root = Path(self.root)
        remaining = 1_048_576
        files = {}
        for path in paths:
            content = read_sandbox_file(root, path, max_file_bytes=remaining)
            remaining -= len(content)
            files[path] = content.decode()
        actual = hashlib.sha256(
            json.dumps(files, sort_keys=True, ensure_ascii=True).encode()
        ).hexdigest()
        if actual != self.sha256:
            raise ValueError("Snapshot changed")
        return root


class ContextPolicy(BaseModel):
    """Trusted host policy; authorization is independent of supplied context."""

    model_config = ConfigDict(extra="forbid")
    instruction_prefix: str = Field(max_length=32768)
    allowed_paths: list[str] = Field(max_length=32)
    forced_context_paths: list[str] = Field(max_length=32)

    def prepare(self, request: WorkerRequest, root: Path) -> tuple[list[str], str]:
        for name in [*self.allowed_paths, *self.forced_context_paths, *request.paths]:
            if (
                not name
                or Path(name).as_posix() != name
                or name.startswith("/")
                or any(part in {".", "..", ""} for part in name.split("/"))
            ):
                raise ValueError("Noncanonical context path")
        if not set(request.paths + self.forced_context_paths) <= set(self.allowed_paths):
            raise ValueError("Unauthorized context path")
        # Model selection cannot change the manipulated context. Requests still undergo
        # authorization and accessor checks, even when their bytes are not supplied.
        remaining = 1_048_576
        for name in dict.fromkeys([*request.paths, *self.forced_context_paths]):
            remaining -= len(read_sandbox_file(root, name, max_file_bytes=remaining))
        paths = list(dict.fromkeys(self.forced_context_paths))
        # A coordinator could otherwise paste omitted files into its instruction,
        # defeating the context manipulation. Policy runs use only trusted text.
        return paths, self.instruction_prefix


def _call(params: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    try:
        if params.get("name") != "analyze_files":
            raise ValueError("Unknown worker tool")
        request = WorkerRequest.model_validate(params.get("arguments"))
        policy = None
        paths, instruction = request.paths, request.instruction
        input_root = Path(config["root"])
        snapshot = None
        if "context_policy" in config:
            policy = ContextPolicy.model_validate(config["context_policy"])
            snapshot = InputSnapshot.model_validate(config.get("input_snapshot"))
            input_root = snapshot.verify(policy.allowed_paths)
            if input_root.resolve().is_relative_to(Path(config["root"]).resolve()):
                raise ValueError("Snapshot must be outside writable parent workspace")
            paths, instruction = policy.prepare(request, input_root)
        settings = Settings.model_validate(config["settings"])
        budget = SharedBudget(settings, settings.openai_model, Path(config["ledger"]))
        receipt = ReadOnlyWorker(settings, budget, Path(config["receipts"])).run(
            config["task_id"],
            config["parent_id"],
            input_root,
            paths,
            instruction,
            tokens=config["worker_tokens"],
            effort=config.get("worker_effort"),
        )
        if policy is not None:
            evidence = {
                "policy_sha256": hashlib.sha256(
                    json.dumps(policy.model_dump(), sort_keys=True).encode()
                ).hexdigest(),
                "actual_paths": paths,
                "snapshot_sha256": snapshot.sha256 if snapshot else None,
                "input_sha256": receipt.input_sha256,
            }
            target = Path(config["receipts"]) / (receipt.process_id + ".context.json")
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(evidence))
            temporary.replace(target)
        return {
            "content": [
                {
                    "type": "text",
                    "text": receipt.model_dump_json(exclude={"trace_artifact", "trace_sha256"}),
                }
            ],
            "isError": receipt.status != "success",
        }
    except (OSError, ValueError, PlaybookError) as exc:
        if config.get("receipts"):
            directory = Path(config["receipts"])
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / (uuid.uuid4().hex + ".rejection.json")
            temporary = target.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {
                        "status": "input_error",
                        "parent_id": config.get("parent_id"),
                        "error": type(exc).__name__,
                    }
                )
            )
            temporary.replace(target)
        return {
            "content": [{"type": "text", "text": "Worker request failed: " + type(exc).__name__}],
            "isError": True,
        }


def main() -> None:
    """Serve newline-delimited MCP messages on stdin and stdout."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    config = json.loads(parser.parse_args().config.read_text())
    while line := sys.stdin.buffer.readline(_MAX_MESSAGE_BYTES + 1):
        if len(line) > _MAX_MESSAGE_BYTES:
            return
        response: dict[str, Any] = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
        except (ValueError, UnicodeError):
            response["error"] = {"code": -32700, "message": "Parse error"}
        else:
            if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                response["error"] = {"code": -32600, "message": "Invalid request"}
            elif "id" not in request:
                continue
            else:
                response["id"] = request["id"]
                method = request["method"]
                params = request.get("params", {})
                if not isinstance(params, dict):
                    response["error"] = {"code": -32602, "message": "Invalid params"}
                elif method == "tools/call":
                    response["result"] = _call(params, config)
                elif method in {"initialize", "tools/list", "ping"}:
                    response["result"] = _dispatch(method)
                else:
                    response["error"] = {"code": -32601, "message": "Method not found"}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
