"""Host-private versioned behavior contracts; candidate code runs only in OS sandbox."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from playbook.eval.sandbox import read_sandbox_file, run_sandbox_command, write_sandbox_file
from playbook.exceptions import SandboxViolationError


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    args: list[Any]
    result: Any


class Verification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["m6-behavior-1"] = "m6-behavior-1"
    kind: Literal["python", "json", "lines"]
    path: str
    function: str = ""
    cases: list[Case] = []
    value: Any = None


def verify(contract: Verification, root: Path) -> bool:
    """Copy only declared artifact bytes; never import candidate code in host process."""
    try:
        content = read_sandbox_file(root, contract.path)
        if contract.kind == "json":
            return strict_equal(json.loads(content), contract.value)
        if contract.kind == "lines":
            return content.decode().splitlines() == contract.value
        # Only arguments enter the untrusted process. Expected results and verdict stay here.
        args_json = json.dumps(json.dumps([c.args for c in contract.cases]))
        script = (
            "import json,runpy\n"
            "m=runpy.run_path('candidate.py')\n"
            f"args=json.loads({args_json})\n"
            f"f=m[{contract.function!r}]\n"
            "results=[f(*a) for a in args]\n"
            "print(json.dumps(results,allow_nan=False))\n"
        )
        with TemporaryDirectory(prefix="m6-verifier-") as directory:
            isolated = Path(directory).resolve()
            write_sandbox_file(isolated, "candidate.py", content)
            write_sandbox_file(isolated, "check.py", script.encode())
            code, output, _ = run_sandbox_command(isolated, ["python", "-I", "check.py"], 3)
            return code == 0 and strict_equal(
                json.loads(output), [c.result for c in contract.cases]
            )
    except (OSError, ValueError, UnicodeError, SandboxViolationError):
        return False


def strict_equal(actual: Any, expected: Any) -> bool:
    """Compare JSON values without Python's bool/number coercion."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return actual == expected
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            strict_equal(a, b) for a, b in zip(actual, expected, strict=True)
        )
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            strict_equal(actual[k], v) for k, v in expected.items()
        )
    return actual == expected
