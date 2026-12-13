"""Stdio MCP endpoint for the benchmark's scoped read-only delegate."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from playbook.eval.tools import execute_tool, tool_definitions
from playbook.exceptions import SandboxViolationError
from playbook.prompts.datasets import ObservedToolCall

_MAX_MESSAGE_BYTES = 1_048_576 + 262_144


def _dispatch(method: str) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": "2024-11-05",
            "serverInfo": {"name": "playbook_delegate", "version": "1.0.0"},
            "capabilities": {"tools": {}},
        }
    if method == "tools/list":
        tool = tool_definitions(["delegate"], {})[0]
        return {
            "tools": [
                {
                    "name": tool["name"],
                    "description": tool["description"],
                    "inputSchema": tool["parameters"],
                }
            ]
        }
    return {}


def _call(params: dict[str, Any], root: Path) -> dict[str, Any]:
    try:
        call = ObservedToolCall.model_validate(
            {
                "tool": params.get("name"),
                "arguments": params.get("arguments"),
                "is_error": False,
            }
        )
        content = execute_tool(call, ["delegate"], root, 0)
    except (OSError, ValueError, SandboxViolationError):
        return {
            "content": [{"type": "text", "text": "Delegate rejected the request or file."}],
            "isError": True,
        }
    return {"content": [{"type": "text", "text": content}], "isError": False}


def main() -> None:
    """Serve newline-delimited MCP messages on stdin and stdout."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    root = parser.parse_args().root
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
                    response["result"] = _call(params, root)
                elif method in {"initialize", "tools/list", "ping"}:
                    response["result"] = _dispatch(method)
                else:
                    response["error"] = {"code": -32601, "message": "Method not found"}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
