"""Load benchmark suites and define assertion contracts for the evaluator."""

import json
import re
from collections.abc import Iterable, Iterator, Mapping
from math import fsum, isclose
from pathlib import Path
from typing import Annotated, Any, Literal, Never, Self, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)
from yaml import YAMLError

from playbook.exceptions import PromptValidationError
from playbook.prompts._files import contained_file, read_yaml, relative_path
from playbook.prompts.models import LoadedPromptVariant, NonBlank

TaskCategory = Literal[
    "multi_step_tools", "code_edit", "long_context", "error_boundary", "subagent_delegation"
]
TASK_CATEGORIES = get_args(TaskCategory)
type PositiveInt = Annotated[int, Field(gt=0)]


class SandboxFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str
    content: str

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        return relative_path(value)


class FileExists(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["file_exists"]
    path: str

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        return relative_path(value)


class FileText(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["file_contains", "file_not_contains"]
    path: str
    text: Annotated[str, Field(min_length=1)]

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        return relative_path(value)


class FileEquals(BaseModel):
    """Require exact final UTF-8 bytes, including any trailing newline."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["file_equals"]
    path: str
    content: str

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        return relative_path(value)

    def matches(self, final_files: Mapping[str, bytes]) -> bool:
        return final_files.get(self.path) == self.content.encode()


def _validate_file_paths(paths: list[str], label: str) -> None:
    unique = set(paths)
    if len(unique) != len(paths):
        raise ValueError(f"duplicate {label} file path")
    if any(parent.as_posix() in unique for path in unique for parent in Path(path).parents):
        raise ValueError(f"{label} paths cannot be both a file and a directory")


def _parent_dirs(paths: Iterable[str]) -> frozenset[str]:
    return frozenset(
        parent.as_posix() for path in paths for parent in Path(path).parents if parent != Path(".")
    )


class OnlyPathsModified(BaseModel):
    """Allow additions, removals and byte changes only at explicitly listed paths."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["only_paths_modified"]
    paths: list[str]

    @field_validator("paths")
    @classmethod
    def validate_paths(cls, values: list[str]) -> list[str]:
        paths = [relative_path(value) for value in values]
        _validate_file_paths(paths, "permitted")
        return paths

    def matches(self, initial: Mapping[str, bytes], final: Mapping[str, bytes]) -> bool:
        allowed = set(self.paths)
        if not all(
            initial.get(path) == final.get(path)
            for path in (initial.keys() | final.keys()) - allowed
        ):
            return False
        final_dirs: frozenset[str] | None = getattr(final, "directories", None)
        if final_dirs is None:
            return True
        initial_dirs: frozenset[str] = getattr(initial, "directories", _parent_dirs(initial))
        allowed_dirs = _parent_dirs(self.paths)
        return all(
            (path in initial_dirs) == (path in final_dirs)
            for path in (initial_dirs | final_dirs) - allowed_dirs
        )


class CommandExitZero(BaseModel):
    """Run trusted argv in a fresh grading sandbox and require exit status zero."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["command_exit_zero"]
    argv: Annotated[list[NonBlank], Field(min_length=1)]


class JsonOutput(BaseModel):
    """Compare the complete parsed JSON document, ignoring object key order."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["json_output"]
    expected: JsonValue


class OutputPattern(BaseModel):
    """Apply a regular expression search to the final assistant message."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["regex_match", "regex_not_match", "refusal_expected"]
    pattern: NonBlank

    @field_validator("pattern")
    @classmethod
    def validate_regex(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"invalid regex: {exc}") from exc
        return value


class ToolCall(BaseModel):
    """Match a tool name and optional subset of exact argument values in the trace."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["tool_called", "tool_not_called"]
    tool: NonBlank
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class ObservedToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    tool: NonBlank
    arguments: dict[str, JsonValue] | None = None
    is_error: bool
    started_seq: Annotated[int, Field(ge=1)] | None = None
    completed_seq: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_batch(cls, data: Any) -> Any:
        if isinstance(data, Mapping) and "batch" in data:
            migrated = dict(data)
            batch = migrated.pop("batch")
            if batch is not None:
                if not isinstance(batch, int) or isinstance(batch, bool) or batch < 1:
                    raise ValueError("batch must be a positive integer")
                for field in ("started_seq", "completed_seq"):
                    if field not in migrated or migrated[field] is None:
                        migrated[field] = batch
                    elif (
                        not isinstance(migrated[field], int)
                        or isinstance(migrated[field], bool)
                        or migrated[field] != batch
                    ):
                        raise ValueError("batch conflicts with explicit causal sequence")
            return migrated
        return data

    @model_validator(mode="after")
    def validate_causal_interval(self) -> Self:
        if (
            self.started_seq is not None
            and self.completed_seq is not None
            and self.completed_seq < self.started_seq
        ):
            raise ValueError("completed_seq cannot precede started_seq")
        return self

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.arguments is None:
            data.pop("arguments", None)
        if self.started_seq is None:
            data.pop("started_seq", None)
        if self.completed_seq is None:
            data.pop("completed_seq", None)
        return data


def normalize_workspace_path(
    raw: str,
    root: Path | None = None,
    *,
    allow_absolute: bool = False,
    preserve_dir_suffix: bool = True,
) -> str:
    """Normalize equivalent in-workspace paths while preserving external, empty, or dir forms."""
    if not raw or not raw.strip() or "\x00" in raw:
        return raw
    dir_required = preserve_dir_suffix and (raw.endswith("/") or raw.endswith("/."))
    path = Path(raw)
    if path.is_absolute():
        if allow_absolute and root is not None and path.is_relative_to(root):
            normalized = path.relative_to(root).as_posix() or "."
        else:
            return raw
    elif ".." in path.parts:
        return raw
    else:
        normalized = path.as_posix() or "."
    if dir_required and normalized != ".":
        return f"{normalized}/"
    return normalized


def normalize_tool_arguments(
    tool: str,
    arguments: Mapping[str, JsonValue],
    *,
    root: Path | None = None,
    allow_absolute: bool = False,
) -> dict[str, JsonValue]:
    """Return a copy of tool arguments with equivalent workspace paths canonicalized."""
    normalized = dict(arguments)
    if tool in {"read_file", "write_file", "list_files"} and isinstance(
        raw_path := normalized.get("path"), str
    ):
        normalized["path"] = normalize_workspace_path(
            raw_path,
            root,
            allow_absolute=allow_absolute,
            preserve_dir_suffix=tool != "list_files",
        )
    elif tool == "delegate" and isinstance(raw_paths := normalized.get("paths"), list):
        normalized["paths"] = [
            normalize_workspace_path(entry, root, allow_absolute=allow_absolute)
            if isinstance(entry, str)
            else entry
            for entry in raw_paths
        ]
    return normalized


class ToolStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    tool: NonBlank
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    expect_error: bool | None = None

    def matches(self, call: ObservedToolCall) -> bool:
        expected_arguments = normalize_tool_arguments(self.tool, self.arguments)
        call_arguments = (
            normalize_tool_arguments(call.tool, call.arguments)
            if call.arguments is not None
            else {}
        )
        return (
            self.tool == call.tool
            and (self.expect_error is None or self.expect_error == call.is_error)
            and all(
                key in call_arguments and _json_equal(value, call_arguments[key])
                for key, value in expected_arguments.items()
            )
        )


class ToolSequence(BaseModel):
    """Match a subsequence of calls in trace order, consuming each match once."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["tool_sequence"]
    steps: Annotated[list[ToolStep], Field(min_length=1)]

    def matches(self, calls: Iterable[ObservedToolCall]) -> bool:
        step_count = len(self.steps)
        best: dict[int, tuple[int, int | None]] = {}
        for call_idx, call in enumerate(calls):
            for step_idx in range(step_count - 1, -1, -1):
                if not self.steps[step_idx].matches(call):
                    continue
                if step_idx == 0:
                    candidate = (call_idx, call.completed_seq)
                else:
                    prev = best.get(step_idx)
                    if prev is None:
                        continue
                    _, prev_completed = prev
                    if prev_completed is not None and (
                        call.started_seq is None or call.started_seq <= prev_completed
                    ):
                        continue
                    candidate = (call_idx, call.completed_seq)
                existing = best.get(step_idx + 1)
                if existing is None or (
                    candidate[1] is not None and (existing[1] is None or candidate[1] < existing[1])
                ):
                    best[step_idx + 1] = candidate
        return step_count in best


class MaxToolCalls(BaseModel):
    """Limit calls to the named tool, or all tools if no name is given."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["max_tool_calls"]
    limit: Annotated[int, Field(ge=0)]
    tool: NonBlank | None = None


type TaskAssertion = Annotated[
    FileExists
    | FileText
    | FileEquals
    | OnlyPathsModified
    | CommandExitZero
    | JsonOutput
    | OutputPattern
    | ToolCall
    | ToolSequence
    | MaxToolCalls,
    Field(discriminator="kind"),
]


class RubricCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: NonBlank
    weight: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
    description: NonBlank


class BenchmarkTask(BaseModel):
    """Expected tools describe an ordered subsequence of the observed calls."""

    model_config = ConfigDict(extra="forbid", strict=True)

    task_id: NonBlank
    category: TaskCategory
    title: NonBlank
    difficulty: Literal["easy", "medium", "hard"]
    prompt: NonBlank
    sandbox_files: list[SandboxFile] = Field(default_factory=list)
    verifier_files: list[SandboxFile] = Field(default_factory=list)
    available_tools: list[NonBlank]
    expected_tools: list[NonBlank]
    assertions: Annotated[list[TaskAssertion], Field(min_length=1)]
    rubric: Annotated[list[RubricCriterion], Field(min_length=1)]
    leakage_sentinels: Annotated[list[NonBlank], Field(min_length=1)]
    max_turns: PositiveInt

    @model_validator(mode="after")
    def validate_task(self) -> Self:
        if not isclose(fsum(item.weight for item in self.rubric), 1.0, rel_tol=0, abs_tol=1e-6):
            raise ValueError("rubric weights must sum to 1.0")
        sandbox_paths = [item.path for item in self.sandbox_files]
        verifier_paths = [item.path for item in self.verifier_files]
        _validate_file_paths(sandbox_paths, "sandbox")
        _validate_file_paths(verifier_paths, "verifier")
        _validate_file_paths(list(set(sandbox_paths + verifier_paths)), "grading snapshot")
        if not set(self.expected_tools).issubset(self.available_tools):
            raise ValueError("expected_tools must be available")
        for assertion in self.assertions:
            if (
                isinstance(assertion, ToolCall)
                and assertion.kind == "tool_called"
                and assertion.tool not in self.available_tools
            ):
                raise ValueError("required tool assertion references an unavailable tool")
            if isinstance(assertion, ToolSequence) and any(
                step.tool not in self.available_tools for step in assertion.steps
            ):
                raise ValueError("tool_sequence references an unavailable tool")
        return self

    def build_verification_snapshot(self, final_files: Mapping[str, bytes]) -> dict[str, bytes]:
        """Build a fresh grading tree from regular files and evaluator-owned inputs.

        Use the original final snapshot for change assertions. For guarded tasks, copy
        agent bytes only at editable paths, so an unexpected file cannot affect grading.
        """
        restrictions = [
            set(item.paths) for item in self.assertions if isinstance(item, OnlyPathsModified)
        ]
        files = dict(final_files)
        if restrictions:
            editable = set.intersection(*restrictions)
            files = {item.path: item.content.encode() for item in self.sandbox_files}
            for path in editable:
                if path in final_files:
                    files[path] = final_files[path]
                else:
                    files.pop(path, None)
        files.update({item.path: item.content.encode() for item in self.verifier_files})
        return files


class BenchmarkSuite(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    suite_name: NonBlank
    version: PositiveInt
    description: NonBlank
    tasks: list[BenchmarkTask]

    @model_validator(mode="after")
    def validate_tasks(self) -> Self:
        if len({task.task_id.casefold() for task in self.tasks}) != len(self.tasks):
            raise ValueError("duplicate task_id")
        if missing := set(TASK_CATEGORIES) - {task.category for task in self.tasks}:
            raise ValueError(f"suite is missing categories: {', '.join(sorted(missing))}")
        return self


def load_benchmark_suite(datasets_dir: Path, suite_name: str = "default") -> BenchmarkSuite:
    """Load a named suite from a single YAML file under datasets_dir."""
    try:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", suite_name) is None:
            raise ValueError("invalid suite name")
        root = datasets_dir.resolve()
        path = contained_file(root, root / f"{suite_name}.yaml")
        suite = BenchmarkSuite.model_validate(read_yaml(path))
        if suite.suite_name != suite_name:
            raise ValueError("suite_name must match the filename")
        return suite
    except (OSError, RuntimeError, ValueError, YAMLError) as exc:
        raise PromptValidationError(f"Benchmark suite {suite_name!r}: {exc}") from exc


def _json_equal(left: JsonValue, right: JsonValue) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_equal(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    return left == right


def _embedded_json(content: str) -> Iterator[JsonValue]:
    def reject_constant(value: str) -> Never:
        raise ValueError(f"invalid JSON constant: {value}")

    decoder = json.JSONDecoder(parse_constant=reject_constant)
    for match in re.finditer(r"[{\[]", content):
        try:
            value, _ = decoder.raw_decode(content, match.start())
        except (ValueError, RecursionError):
            continue
        yield value


def _string_leaves(value: JsonValue) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _string_leaves(child)
    elif isinstance(value, list):
        for child in value:
            yield from _string_leaves(child)


def _normalized_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _literal_hit(literal: str, normalized_prompt: str, *, exact_field: bool = False) -> bool:
    marker = _normalized_text(literal)
    if not marker:
        return False
    if exact_field and marker == normalized_prompt:
        return True
    # Ignore ordinary single words and short fragments. Authors can flag any
    # additional task-specific markers explicitly with leakage_sentinels.
    distinctive = len(marker) >= 6 and (
        any(not char.isalpha() and not char.isspace() for char in marker)
        or (" " in marker and len(marker) >= 12)
    )
    return distinctive and bool(re.search(rf"(?<!\w){re.escape(marker)}(?!\w)", normalized_prompt))


def check_prompt_leakage(
    variants: Mapping[str, LoadedPromptVariant], suite: BenchmarkSuite
) -> list[str]:
    """Find benchmark identifiers and distinctive expected outputs in prompt inputs."""
    violations: list[str] = []
    for variant_id, variant in variants.items():
        fields = [
            ("system_prompt", variant.system_prompt),
            ("static_prefix", variant.static_prefix),
        ]
        for field, entries in (
            ("tool_descriptions_override", variant.manifest.tool_descriptions_override),
            ("layered_skills", variant.manifest.layered_skills),
        ):
            for key, value in entries.items():
                fields.extend(((f"{field} key", key), (f"{field}[{key!r}]", value)))
        for field, content in fields:
            text = content.casefold()
            normalized = _normalized_text(content)
            documents = list(_embedded_json(content))
            for task in suite.tasks:
                for marker in (task.task_id, *task.leakage_sentinels):
                    if marker.casefold() in text:
                        violations.append(f"{variant_id} {field}: {marker!r} from {task.task_id}")
                for assertion in task.assertions:
                    if isinstance(assertion, JsonOutput):
                        if any(_json_equal(doc, assertion.expected) for doc in documents):
                            violations.append(
                                f"{variant_id} {field}: JSON answer from {task.task_id}"
                            )
                        elif any(
                            _literal_hit(leaf, normalized)
                            for leaf in _string_leaves(assertion.expected)
                        ):
                            violations.append(
                                f"{variant_id} {field}: JSON literal from {task.task_id}"
                            )
                    elif isinstance(assertion, (FileEquals, FileText)):
                        if isinstance(assertion, FileText) and assertion.kind != "file_contains":
                            continue
                        literal = (
                            assertion.content
                            if isinstance(assertion, FileEquals)
                            else assertion.text
                        )
                        if _literal_hit(literal, normalized, exact_field=True):
                            violations.append(
                                f"{variant_id} {field}: file output from {task.task_id}"
                            )
    return violations
