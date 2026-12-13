"""Frozen paired factorial plans and exclusive receipts."""

import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from playbook.eval.sandbox import read_sandbox_file, write_sandbox_file
from playbook.exceptions import EvalError
from playbook.experiments.verifiers import Verification, verify

VARIANTS = ("B", "T", "S", "V", "TS", "TV", "SV", "TSV", "C")
CATEGORIES = ("code_edit", "multi_step_tools", "long_context", "error_boundary")


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    family: str
    category: Literal["code_edit", "multi_step_tools", "long_context", "error_boundary"]
    instruction: str
    files: dict[str, str]
    expected: dict[str, str] = Field(repr=False)
    hidden_verifier: Verification | None = Field(default=None, repr=False)
    metadata: dict[str, str] = Field(default_factory=dict)
    provenance: str


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["m6-a-1"] = "m6-a-1"
    trial: str
    task: str
    family: str
    category: str
    variant: str
    repeat: int
    status: Literal[
        "success",
        "task_failure",
        "approval_denied",
        "transport_error",
        "timeout",
        "budget_aborted",
        "rate_limited",
        "interrupted",
        "not_run",
    ]
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cached_input_tokens: int | None = Field(default=None, ge=0)
    judge_tokens: int | None = Field(default=None, ge=0)
    offline: bool = False

    @property
    def tokens(self) -> int | None:
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def render(variant: str, root: Path) -> str:
    if variant not in VARIANTS:
        raise EvalError("Unknown variant")
    body = (root / ("compact.md" if variant == "C" else "base.md")).read_text()
    for factor, file in (("T", "tools.md"), ("V", "verify.md")):
        if factor in variant:
            body += (root / file).read_text()
    return body + (
        "\nRead skills.md when relevant.\n"
        if "S" in variant
        else "\nSkills:\n" + (root / "skills.md").read_text()
    )


def load_tasks(path: Path) -> list[Task]:
    tasks = [Task.model_validate(item) for item in json.loads(path.read_text())]
    if len({t.id for t in tasks}) != len(tasks):
        raise EvalError("Duplicate task IDs")
    for task in tasks:
        for name in (
            *task.files,
            *task.expected,
            *((task.hidden_verifier.path,) if task.hidden_verifier else ()),
        ):
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise EvalError("Unsafe task path")
        if set(task.files) & {"AGENTS.md", "skills.md"}:
            raise EvalError("Reserved harness path")
    return tasks


def freeze(tasks: list[Task], root: Path, *, formal: bool, seed: int) -> dict:
    required = 120 if formal else 20
    counts = Counter(t.category for t in tasks)
    if len(tasks) != required or any(counts[c] != required // 4 for c in CATEGORIES):
        raise EvalError(f"Need {required} balanced tasks; found {dict(counts)}")
    rng = random.Random(seed)
    blocks = [(t.id, r) for t in tasks for r in range(3 if formal else 2)]
    rng.shuffle(blocks)
    schedule = []
    for task, repeat in blocks:
        order = list(VARIANTS)
        rng.shuffle(order)
        schedule.extend(
            {"trial": f"{task}-{repeat}-{v}", "task": task, "repeat": repeat, "variant": v}
            for v in order
        )
    payload = {
        "schema_version": "m6-a-1",
        "formal": formal,
        "seed": seed,
        "tasks": [t.model_dump() for t in tasks],
        "prompts": {v: render(v, root) for v in VARIANTS},
        "skills": (root / "skills.md").read_text(),
        "schedule": schedule,
        "budget": "unlimited",
        "concurrency": 2,
        "timeout_seconds": 180,
        "max_turns": 12,
        "verifier_sha256": digest(
            {
                name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                for name in ("core.py", "verifiers.py", "../eval/sandbox.py")
            }
        ),
    }
    return {**payload, "sha256": digest(payload)}


def save_exclusive(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)


def materialize(task: Task, root: Path, skills: str) -> None:
    for name, content in {**task.files, "skills.md": skills}.items():
        write_sandbox_file(root, name, content.encode())


def grade(task: Task, root: Path) -> bool:
    if task.hidden_verifier is not None:
        return verify(task.hidden_verifier, root)
    try:
        return all(
            read_sandbox_file(root, name) == text.encode() for name, text in task.expected.items()
        )
    except (OSError, ValueError):
        return False
