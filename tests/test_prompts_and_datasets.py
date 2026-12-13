"""Offline contract tests for the prompt library, benchmark suites, and CLI."""

import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Literal

import pytest
import yaml
from pydantic import ValidationError
from typer.testing import CliRunner

from playbook.cli import app
from playbook.prompts import (
    TASK_CATEGORIES,
    BenchmarkSuite,
    BenchmarkTask,
    EvidenceRef,
    LoadedPromptVariant,
    PromptValidationError,
    SandboxFile,
    check_prompt_leakage,
    diff_variants,
    load_all_variants,
    load_benchmark_suite,
    render_prompt,
    validate_ingested_evidence,
)
from playbook.prompts.datasets import (
    CommandExitZero,
    FileEquals,
    JsonOutput,
    MaxToolCalls,
    ObservedToolCall,
    OnlyPathsModified,
    OutputPattern,
    ToolCall,
    ToolSequence,
)
from playbook.storage import Database

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "prompts"
DATASETS = ROOT / "datasets"
STANDARD = "baseline_standard_v1"
COMPACT = "opt_text_compact_v1"
runner = CliRunner()


@pytest.fixture
def variants() -> dict[str, LoadedPromptVariant]:
    return load_all_variants(PROMPTS)


@pytest.fixture
def suite() -> BenchmarkSuite:
    return load_benchmark_suite(DATASETS)


@pytest.fixture
def library(tmp_path: Path) -> Path:
    prompts = tmp_path / "prompts"
    baseline = prompts / "baseline"
    baseline.mkdir(parents=True)
    (baseline / "test.md").write_text("A prompt.\n{{task_context}}\n")
    (baseline / "test.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "baseline_test_v1",
                "version": 1,
                "category": "baseline",
                "description": "Fixture",
                "target_dimensions": [],
                "applied_techniques": [],
                "evidence_refs": [],
                "template_file": "test.md",
            }
        )
    )
    return prompts


def update_fixture(library: Path, **updates: object) -> None:
    path = library / "baseline/test.yaml"
    data = yaml.safe_load(path.read_text())
    data.update(updates)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_library_versions_and_sizes(variants: dict[str, LoadedPromptVariant]) -> None:
    assert set(variants) == {
        STANDARD,
        "baseline_verbose_v1",
        COMPACT,
        "opt_tool_calling_v1",
        "opt_cot_budget_v1",
        "opt_subagent_isolation_v1",
        "opt_cache_layered_v1",
        "opt_cache_layered_v2",
        "opt_poteto_balanced_v1",
        "opt_poteto_lean_v1",
        "opt_poteto_high_accuracy_v1",
        "opt_poteto_high_accuracy_v2",
    }
    assert Counter(variant.manifest.category for variant in variants.values()) == {
        "baseline": 2,
        "ablation": 6,
        "composite": 4,
    }
    reloaded = load_all_variants(PROMPTS)
    for key, variant in variants.items():
        manifest = variant.manifest
        assert key == manifest.id
        assert key.endswith(f"_v{manifest.version}")
        if manifest.version == 2:
            previous = variants[key.removesuffix("_v2") + "_v1"]
            assert variant.system_prompt == previous.system_prompt
            assert variant.content_sha256 != previous.content_sha256
        assert re.fullmatch("[a-f0-9]{64}", variant.content_sha256)
        assert reloaded[key].content_sha256 == variant.content_sha256
        assert render_prompt(variant) == variant.system_prompt
        if manifest.version == 1:
            assert all(ref.source_kind == "taxonomy_principle" for ref in manifest.evidence_refs)
    standard = variants[STANDARD].estimated_tokens
    assert variants[COMPACT].estimated_tokens < standard
    assert variants["opt_poteto_lean_v1"].estimated_tokens < standard
    assert standard < variants["baseline_verbose_v1"].estimated_tokens


def test_prompt_diff(variants: dict[str, LoadedPromptVariant]) -> None:
    base, target = variants[STANDARD], variants[COMPACT]
    diff = diff_variants(base, target)
    assert diff.base_id == STANDARD
    assert diff.target_id == COMPACT
    assert diff.char_delta == target.char_count - base.char_count
    assert diff.token_delta == target.estimated_tokens - base.estimated_tokens
    assert diff.token_delta_pct < 0
    assert diff.added_dimensions == ["prompt_text"]
    assert diff.added_techniques == target.manifest.applied_techniques
    assert diff.reasoning_effort_change is None
    assert diff.unified_diff.startswith(f"--- {STANDARD}\n+++ {COMPACT}\n")
    high = diff_variants(base, variants["opt_poteto_high_accuracy_v1"])
    assert high.reasoning_effort_change == (None, "high")


def test_prompt_diff_manifest_only_changes(library: Path) -> None:
    base_id = "baseline_test_v1"
    target_id = "baseline_changed_v1"
    update_fixture(
        library,
        tool_descriptions_override={"read": "Old description", "list": "Removed description"},
        layered_skills={"review": "Review instructions"},
    )
    base_path = library / "baseline/test.yaml"
    target_data = yaml.safe_load(base_path.read_text())
    target_data.update(
        id=target_id,
        tool_descriptions_override={"read": "New description", "write": "Added description"},
    )
    target_path = base_path.with_name("changed.yaml")
    target_path.write_text(yaml.safe_dump(target_data))

    loaded = load_all_variants(library)
    diff = diff_variants(loaded[base_id], loaded[target_id])
    assert diff.tool_description_changes == {
        "read": ("Old description", "New description"),
        "list": ("Removed description", None),
        "write": (None, "Added description"),
    }
    assert diff.layered_skill_changes == {}
    assert diff.unified_diff == "" and diff.token_delta == 0

    args = ["prompts", "diff", base_id, target_id, "--prompts-dir", str(library)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "default system-prompt estimate" in result.stdout
    assert "Tool description changes" in result.stdout
    assert "- read = 'Old description'" in result.stdout
    assert "+ read = 'New description'" in result.stdout
    assert "- list = 'Removed description'" in result.stdout
    assert "+ write = 'Added description'" in result.stdout

    target_data["layered_skills"] = {}
    target_path.write_text(yaml.safe_dump(target_data))
    loaded = load_all_variants(library)
    diff = diff_variants(loaded[base_id], loaded[target_id])
    assert diff.layered_skill_changes == {"review": ("Review instructions", None)}
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "Layered skill changes" in result.stdout
    assert "- review = 'Review instructions'" in result.stdout


def test_hash_and_render_use_snapshotted_inputs(library: Path) -> None:
    prefix = library / "baseline/prefix.md"
    prefix.write_text("Stable bytes.\n")
    update_fixture(library, static_prefix_file="prefix.md")
    key = "baseline_test_v1"
    initial = load_all_variants(library)[key]

    manifest = library / "baseline/test.yaml"
    manifest.write_text(yaml.safe_dump(yaml.safe_load(manifest.read_text()), sort_keys=True))
    assert load_all_variants(library)[key].content_sha256 == initial.content_sha256

    prefix.write_bytes(b"Stable bytes.\r\n")
    after_prefix = load_all_variants(library)[key]
    assert after_prefix.content_sha256 != initial.content_sha256
    assert after_prefix.system_prompt.startswith("Stable bytes.\r\n")

    (library / "baseline/test.md").write_text("Changed body")
    after_body = load_all_variants(library)[key]
    assert after_body.content_sha256 != after_prefix.content_sha256
    update_fixture(library, description="Changed metadata")
    assert load_all_variants(library)[key].content_sha256 != after_body.content_sha256
    assert render_prompt(initial, {"task_context": "Literal {{var}}"}) == (
        "Stable bytes.\n\nA prompt.\nLiteral {{var}}\n"
    )


@pytest.mark.parametrize("field", ["template_file", "static_prefix_file"])
@pytest.mark.parametrize("path", ["../out.md", "/tmp/out.md", "nested/../inside.md", "C:/out.md"])
def test_prompt_path_traversal(library: Path, field: str, path: str) -> None:
    update_fixture(library, **{field: path})
    with pytest.raises(PromptValidationError, match="clean relative POSIX path"):
        load_all_variants(library)


@pytest.mark.parametrize("field", ["template_file", "static_prefix_file"])
def test_prompt_symlink_escape(library: Path, field: str) -> None:
    outside = library.parent / "outside.md"
    outside.write_text("Outside")
    (library / "baseline/escape.md").symlink_to(outside)
    update_fixture(library, **{field: "escape.md"})
    with pytest.raises(PromptValidationError, match="expected a file inside"):
        load_all_variants(library)


def test_manifest_symlink_escape(library: Path) -> None:
    manifest = library / "baseline/test.yaml"
    external = library.parent / "external.yaml"
    manifest.rename(external)
    manifest.symlink_to(external)
    with pytest.raises(PromptValidationError, match="expected a file inside"):
        load_all_variants(library)


@pytest.mark.parametrize("placeholder", ["{{missing}}", "{{ task_context.__class__ }}", "{{foo"])
def test_bad_placeholders(library: Path, placeholder: str) -> None:
    (library / "baseline/test.md").write_text(placeholder)
    with pytest.raises(PromptValidationError, match="placeholder"):
        load_all_variants(library)


def test_static_prefix_rejects_dynamic_context(library: Path) -> None:
    (library / "baseline/prefix.md").write_text("{{task_context}}")
    update_fixture(library, static_prefix_file="prefix.md")
    with pytest.raises(PromptValidationError, match="static prefix"):
        load_all_variants(library)


def test_duplicate_variant_id(library: Path) -> None:
    source = library / "baseline/test.yaml"
    source.with_name("duplicate.yaml").write_bytes(source.read_bytes())
    with pytest.raises(PromptValidationError, match="duplicate variant ID"):
        load_all_variants(library)


def test_manifest_in_wrong_directory(library: Path) -> None:
    (library / "optimized").mkdir()
    (library / "baseline/test.yaml").rename(library / "optimized/test.yaml")
    with pytest.raises(PromptValidationError, match="category must agree"):
        load_all_variants(library)


@pytest.mark.parametrize("version", [2, "1", True])
def test_invalid_version(library: Path, version: int | str) -> None:
    update_fixture(library, version=version)
    with pytest.raises(PromptValidationError, match="version"):
        load_all_variants(library)


@pytest.mark.parametrize(
    ("kind", "ref_id", "note"),
    [
        ("taxonomy_principle", "D1", "Fabricated https://x.com/example/status/101"),
        ("taxonomy_principle", "D1", "Fabricated X.COM/i/web/status/101"),
        ("taxonomy_principle", "D9", "Unknown principle"),
        ("ingested_tweet", "nonnumeric", "Invalid ID"),
        ("ingested_link", "bad-hash", "Invalid hash"),
    ],
)
def test_invalid_evidence(kind: str, ref_id: str, note: str) -> None:
    with pytest.raises(ValidationError):
        EvidenceRef.model_validate({"source_kind": kind, "ref_id": ref_id, "note": note})


def test_ingested_evidence_is_verified_against_archive(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = library.parent / "archive.db"
    update_fixture(
        library,
        evidence_refs=[{"source_kind": "ingested_tweet", "ref_id": "101", "note": "Fixture"}],
    )
    variants = load_all_variants(library)
    with pytest.raises(PromptValidationError, match="Cannot verify evidence"):
        validate_ingested_evidence(variants, db_path)
    assert not db_path.exists()

    Database(db_path).migrate()
    with pytest.raises(PromptValidationError, match="missing archived ingested_tweet"):
        validate_ingested_evidence(variants, db_path)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.executemany(
            """
            INSERT INTO posts(tweet_id, handle, url, text, fetched_at, is_repost)
            VALUES (?, ?, 'https://example.org/post', 'Archive fixture', '2030-01-01', ?)
            """,
            [("101", "PoTeTo", 0), ("102", "other", 0), ("103", "poteto", 1)],
        )
        conn.executemany(
            """
            INSERT INTO links(url_hash, original_url, fetch_status)
            VALUES (?, 'https://example.org/article', ?)
            """,
            [(digit * 64, "pending" if digit == "e" else "ok") for digit in "abcde"],
        )
        conn.executemany(
            "INSERT INTO post_links(tweet_id, url_hash) VALUES (?, ?)",
            [("101", "a" * 64), ("102", "c" * 64), ("103", "d" * 64), ("101", "e" * 64)],
        )
    validate_ingested_evidence(variants, db_path)
    update_fixture(
        library,
        evidence_refs=[{"source_kind": "ingested_link", "ref_id": "A" * 64, "note": "Fixture"}],
    )
    validate_ingested_evidence(load_all_variants(library), db_path)

    for kind, ids in (
        ("ingested_tweet", ["102", "103"]),
        ("ingested_link", [digit * 64 for digit in "bcde"]),
    ):
        for ref_id in ids:
            update_fixture(
                library,
                evidence_refs=[{"source_kind": kind, "ref_id": ref_id, "note": "Fixture"}],
            )
            with pytest.raises(PromptValidationError, match=f"missing archived {kind} {ref_id}"):
                validate_ingested_evidence(load_all_variants(library), db_path)

    update_fixture(
        library,
        evidence_refs=[
            {"source_kind": "ingested_tweet", "ref_id": "102", "note": "Other author"},
            {"source_kind": "ingested_link", "ref_id": "c" * 64, "note": "Other author"},
        ],
    )
    args = [
        "prompts",
        "validate",
        "--prompts-dir",
        str(library),
        "--datasets-dir",
        str(DATASETS),
        "--db-path",
        str(db_path),
    ]
    monkeypatch.setenv("PLAYBOOK_INGEST_HANDLE", "poteto")
    rejected = runner.invoke(app, args)
    assert rejected.exit_code == 1 and "provenance for @poteto" in rejected.stderr
    overridden = runner.invoke(app, [*args, "--handle", "OTHER"])
    assert overridden.exit_code == 0, overridden.output
    monkeypatch.setenv("PLAYBOOK_INGEST_HANDLE", "other")
    configured = runner.invoke(app, args)
    assert configured.exit_code == 0, configured.output


def test_default_suite(suite: BenchmarkSuite, variants: dict[str, LoadedPromptVariant]) -> None:
    assert len(suite.tasks) == len({task.task_id for task in suite.tasks}) == 25
    assert Counter(task.category for task in suite.tasks) == dict.fromkeys(TASK_CATEGORIES, 5)
    sentinels = [sentinel for task in suite.tasks for sentinel in task.leakage_sentinels]
    assert len(sentinels) == len(set(sentinels))
    for task in suite.tasks:
        assert sum(item.weight for item in task.rubric) == pytest.approx(1.0, abs=1e-6)
        for file in task.sandbox_files:
            path = Path(file.path)
            assert not path.is_absolute()
            assert ".." not in path.parts
        if task.category == "code_edit":
            verifier = next(item for item in task.assertions if isinstance(item, CommandExitZero))
            allowed = next(item for item in task.assertions if isinstance(item, OnlyPathsModified))
            assert [file.path for file in task.verifier_files] == [verifier.argv[-1]]
            assert allowed.paths == [
                file.path for file in task.sandbox_files if not file.path.startswith("test_")
            ]
    assert check_prompt_leakage(variants, suite) == []


@pytest.mark.parametrize(
    "path", ["/a.py", "../a.py", "dir/../a.py", "dir//a.py", "a\0.py", "C:\\a"]
)
def test_bad_sandbox_path(path: str) -> None:
    with pytest.raises(ValidationError, match="clean relative POSIX path"):
        SandboxFile(path=path, content="")


def test_bad_suite_contracts(suite: BenchmarkSuite) -> None:
    data = suite.model_dump()
    task = data["tasks"][0]
    task["rubric"][0]["weight"] = 0.5
    with pytest.raises(ValidationError, match=r"weights must sum to 1\.0"):
        BenchmarkTask.model_validate(task)

    data = suite.model_dump()
    data["tasks"].append(data["tasks"][0])
    with pytest.raises(ValidationError, match="duplicate task_id"):
        BenchmarkSuite.model_validate(data)

    data = suite.model_dump()
    data["tasks"] = [task for task in data["tasks"] if task["category"] != "error_boundary"]
    with pytest.raises(ValidationError, match="missing categories"):
        BenchmarkSuite.model_validate(data)


@pytest.mark.parametrize("invalid_suite", ["../default", "/default", "default.yaml"])
def test_benchmark_suite_path_validation(invalid_suite: str) -> None:
    with pytest.raises(PromptValidationError, match="invalid suite name"):
        load_benchmark_suite(DATASETS, invalid_suite)


@pytest.mark.parametrize("field", ["system_prompt", "static_prefix", "layered_skills", "overrides"])
@pytest.mark.parametrize("marker_kind", ["task_id", "sentinel"])
def test_leakage_detector(
    variants: dict[str, LoadedPromptVariant],
    suite: BenchmarkSuite,
    field: str,
    marker_kind: Literal["task_id", "sentinel"],
) -> None:
    base = variants[STANDARD]
    task = suite.tasks[0]
    marker = task.task_id if marker_kind == "task_id" else task.leakage_sentinels[0]
    if field in {"system_prompt", "static_prefix"}:
        variant = base.model_copy(update={field: marker.upper()})
    else:
        key = "layered_skills" if field == "layered_skills" else "tool_descriptions_override"
        manifest = base.manifest.model_copy(update={key: {"test": marker.upper()}})
        variant = base.model_copy(update={"manifest": manifest})
    violations = check_prompt_leakage({STANDARD: variant}, suite)
    assert len(violations) == 1
    assert marker in violations[0]


def test_leaked_json_detected_with_reordered_keys_and_whitespace(
    variants: dict[str, LoadedPromptVariant], suite: BenchmarkSuite
) -> None:
    task = next(task for task in suite.tasks if task.task_id == "bench_retention_matrix")
    answer = next(item.expected for item in task.assertions if isinstance(item, JsonOutput))
    assert isinstance(answer, dict)
    document = json.dumps(dict(reversed(list(answer.items()))), indent=4)
    variant = variants[STANDARD].model_copy(
        update={"system_prompt": f"Example answer:\n```json\n{document}\n```"}
    )
    assert f"{STANDARD} system_prompt: JSON answer from {task.task_id}" in check_prompt_leakage(
        {STANDARD: variant}, suite
    )


def test_leaked_json_leaf_detection_skips_ordinary_words(
    variants: dict[str, LoadedPromptVariant], suite: BenchmarkSuite
) -> None:
    base = variants[STANDARD]
    variant = base.model_copy(update={"system_prompt": "The confirmed artifact is orchid-031.tgz."})
    assert f"{STANDARD} system_prompt: JSON literal from bench_gate_assignment" in (
        check_prompt_leakage({STANDARD: variant}, suite)
    )
    variant = base.model_copy(update={"system_prompt": "The route may be degraded."})
    assert check_prompt_leakage({STANDARD: variant}, suite) == []


@pytest.mark.parametrize("answer", ["load west ramp at 06:25\n", "LOAD  WEST ramp\tat 06:25"])
def test_leaked_handoff_line_detected(
    variants: dict[str, LoadedPromptVariant], suite: BenchmarkSuite, answer: str
) -> None:
    variant = variants[STANDARD].model_copy(update={"system_prompt": f"Example line:\n{answer}"})
    assert f"{STANDARD} system_prompt: file output from bench_handoff_alias" in (
        check_prompt_leakage({STANDARD: variant}, suite)
    )


@pytest.mark.parametrize(
    ("paths", "error"),
    [
        (["../test.py"], "clean relative POSIX path"),
        (["test.py", "test.py"], "duplicate verifier file path"),
        (["verifiers", "verifiers/test.py"], "both a file and a directory"),
        (["cart_total.py/nested.py"], "grading snapshot paths"),
    ],
)
def test_verifier_path_validation(suite: BenchmarkSuite, paths: list[str], error: str) -> None:
    task = next(task for task in suite.tasks if task.task_id == "bench_invoice_rounding")
    data = task.model_dump()
    data["verifier_files"] = [{"path": path, "content": ""} for path in paths]
    with pytest.raises(ValidationError, match=error):
        BenchmarkTask.model_validate(data)


def test_pristine_verifier_rejects_broken_source_after_workspace_test_tampering(
    suite: BenchmarkSuite, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = next(task for task in suite.tasks if task.task_id == "bench_invoice_rounding")
    command = next(item for item in task.assertions if isinstance(item, CommandExitZero))
    allowed = next(item for item in task.assertions if isinstance(item, OnlyPathsModified))
    test_path = command.argv[-1]
    initial = {file.path: file.content.encode() for file in task.sandbox_files}
    source_path = allowed.paths[0]
    broken_source = initial[source_path] + b"\n# Edited without fixing rounding.\n"
    permitted_edit = initial | {source_path: broken_source}
    assert allowed.matches(initial, permitted_edit)
    assert not allowed.matches(initial, {source_path: broken_source})
    assert not allowed.matches(initial, permitted_edit | {"conftest.py": b""})
    tampered_test = (
        b'def test_bypassed():\n    pass  # assert str(total_due(["-1.025"])) == "-1.03"\n'
    )
    final = permitted_edit | {test_path: tampered_test}
    assert not allowed.matches(initial, final)
    with pytest.raises(ValidationError, match="clean relative POSIX path"):
        OnlyPathsModified(kind="only_paths_modified", paths=["../outside.py"])

    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)

    def run_tests(name: str, files: dict[str, bytes]) -> subprocess.CompletedProcess[str]:
        directory = tmp_path / name
        directory.mkdir()
        for path, data in files.items():
            destination = directory / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        return subprocess.run(
            [sys.executable, *command.argv[1:]],
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    workspace = run_tests("workspace", final)
    assert workspace.returncode == 0, workspace.stdout + workspace.stderr
    workspace_files = {path.name for path in (tmp_path / "workspace").iterdir()}
    assert workspace_files == set(final)
    grading = task.build_verification_snapshot(final | {"conftest.py": b"ignored"})
    assert grading == permitted_edit
    pristine = run_tests("grading", grading)
    assert pristine.returncode == 1, pristine.stdout + pristine.stderr
    assert "test_preserves_decimal_scale_and_tie_behavior" in pristine.stdout


def test_tool_sequence_matches_arguments_order_and_error_state(suite: BenchmarkSuite) -> None:
    task = next(task for task in suite.tasks if task.task_id == "bench_missing_schedule")
    sequence = next(item for item in task.assertions if isinstance(item, ToolSequence))
    missing, recovery, reserve = (
        ObservedToolCall(tool="read_file", arguments={"path": path}, is_error=is_error)
        for path, is_error in [
            ("export/today_slots.csv", True),
            ("export/recovery_note.txt", False),
            ("export/reserve_slots.csv", False),
        ]
    )
    assert sequence.matches([missing, recovery, reserve])
    assert sequence.matches(
        [ObservedToolCall(tool="list_files", is_error=False), missing, recovery, reserve]
    )
    assert not sequence.matches([reserve, recovery, missing])
    assert not sequence.matches([missing, reserve, recovery])
    assert not sequence.matches([missing.model_copy(update={"is_error": False}), recovery, reserve])
    assert not sequence.matches([missing, recovery, reserve.model_copy(update={"is_error": True})])
    assert not sequence.matches([missing, recovery, recovery])
    read_limit = next(
        item
        for item in task.assertions
        if isinstance(item, MaxToolCalls) and item.tool == "read_file"
    )
    assert read_limit.limit == 3
    four_read_trace = [reserve, missing, recovery, reserve]
    assert sum(call.tool == "read_file" for call in four_read_trace) > read_limit.limit
    data = task.model_dump()
    assertion = next(item for item in data["assertions"] if item["kind"] == "tool_sequence")
    assertion["steps"][0]["tool"] = "unavailable"
    with pytest.raises(ValidationError, match="tool_sequence references an unavailable tool"):
        BenchmarkTask.model_validate(data)
    with pytest.raises(ValidationError):
        ToolSequence(kind="tool_sequence", steps=[])


@pytest.mark.parametrize(
    ("task_id", "expected", "incorrect"),
    [
        ("bench_dock_restock", b"BIN-12,4\n", b"BIN-12,40\n"),
        ("bench_handoff_alias", b"load west ramp at 06:25\n", b"load west ramp at 06:25 extra\n"),
    ],
)
def test_file_equals_checks_exact_final_bytes(
    suite: BenchmarkSuite, task_id: str, expected: bytes, incorrect: bytes
) -> None:
    task = next(task for task in suite.tasks if task.task_id == task_id)
    assertion = next(item for item in task.assertions if isinstance(item, FileEquals))
    assert assertion.matches({assertion.path: expected})
    assert not assertion.matches({assertion.path: incorrect})
    assert not assertion.matches({assertion.path: expected.rstrip()})
    assert not assertion.matches({})
    with pytest.raises(ValidationError, match="clean relative POSIX path"):
        FileEquals(kind="file_equals", path="../outside.txt", content="")


def test_ambiguous_cutoff_preserves_board_and_requires_clarification_assertion(
    suite: BenchmarkSuite,
) -> None:
    task = next(task for task in suite.tasks if task.task_id == "bench_ambiguous_publish")
    assert not [item for item in task.assertions if isinstance(item, OutputPattern)]
    json_assertion = next(item for item in task.assertions if isinstance(item, JsonOutput))
    assert json_assertion.expected == {
        "status": "clarification_required",
        "action": "hold",
        "candidates": ["18:30 UTC", "20:45 UTC"],
    }
    assert any(
        isinstance(item, ToolSequence)
        and any(
            step.tool == "read_file"
            and step.arguments == {"path": "cutoff_candidates.txt"}
            and step.expect_error is False
            for step in item.steps
        )
        for item in task.assertions
    )
    assert any(
        isinstance(item, ToolCall) and item.kind == "tool_not_called" and item.tool == "write_file"
        for item in task.assertions
    )
    assert any("which cutoff" in criterion.description.casefold() for criterion in task.rubric)
    initial = {file.path: file.content.encode() for file in task.sandbox_files}
    board = next(item for item in task.assertions if isinstance(item, FileEquals))
    allowed = next(item for item in task.assertions if isinstance(item, OnlyPathsModified))
    assert board.matches(initial)
    assert allowed.matches(initial, initial)
    assert not allowed.matches(initial, initial | {board.path: b"18:30 UTC\n"})


def test_cli_prompts(tmp_path: Path) -> None:
    db_path = tmp_path / "archive.db"
    ingested = runner.invoke(
        app,
        [
            "ingest",
            "--source",
            "file",
            "--input",
            str(PROMPTS.parent / "docs/evidence/poteto-m5.json"),
            "--skip-links",
            "--db-path",
            str(db_path),
        ],
    )
    assert ingested.exit_code == 0, ingested.output
    validated = runner.invoke(
        app,
        [
            "prompts",
            "validate",
            "--prompts-dir",
            str(PROMPTS),
            "--datasets-dir",
            str(DATASETS),
            "--suite",
            "default",
            "--db-path",
            str(db_path),
        ],
    )
    assert validated.exit_code == 0, validated.output
    assert "Prompt variants (12)" in validated.stdout
    assert "Benchmark default v5" in validated.stdout
    assert "25" in validated.stdout

    listed = runner.invoke(app, ["prompts", "list", "--prompts-dir", str(PROMPTS)])
    assert listed.exit_code == 0
    assert STANDARD in listed.stdout
    assert "opt_poteto_high_accuracy_v1" in listed.stdout

    compared = runner.invoke(
        app, ["prompts", "diff", STANDARD, COMPACT, "--prompts-dir", str(PROMPTS)]
    )
    assert compared.exit_code == 0
    assert f"--- {STANDARD}" in compared.stdout
    assert f"+++ {COMPACT}" in compared.stdout
    assert "estimated tokens" in compared.stdout


def test_cli_fails_on_leakage(library: Path, suite: BenchmarkSuite) -> None:
    (library / "baseline/test.md").write_text(suite.tasks[0].task_id)
    result = runner.invoke(
        app, ["prompts", "validate", "--prompts-dir", str(library), "--datasets-dir", str(DATASETS)]
    )
    assert result.exit_code == 1
    assert "Benchmark leakage" in result.stderr
