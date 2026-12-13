"""Offline report generation and CLI regressions."""

import base64
import hashlib
import json
import shlex
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest
import yaml
from typer.testing import CliRunner, Result

from playbook.cli import app
from playbook.config import Settings
from playbook.eval.engine import EvalEngine
from playbook.eval.metrics import aggregate_variant_metrics, prices_from_run_config
from playbook.eval.models import METRICS_SCHEMA_VERSION
from playbook.eval.runners import provider_instructions, system_instructions
from playbook.exceptions import ReportError
from playbook.ingest.file_source import load_snapshot
from playbook.prompts import load_all_variants, load_benchmark_suite
from playbook.report import ReportGenerator, RunReportBundle
from playbook.report import generator as report_generator
from playbook.report.models import redact_unsafe_urls_in_text
from playbook.report.render import render_variant
from playbook.storage import Database, PlaybookRepository
from playbook.storage.models import EvalRunRecord, LinkRecord, PostRecord, TaskResultRecord

ROOT = Path(__file__).resolve().parents[1]
BASE = "baseline_standard_v1"
ABLATION = "opt_text_compact_v1"
TIE = "opt_tool_calling_v1"
DOMINATED = "opt_cot_budget_v1"
CHEAP = "opt_subagent_isolation_v1"


def _nested_sh_c(levels: int, command: str) -> str:
    current = command
    for _ in range(levels):
        current = f"sh -c {shlex.quote(current)}"
    return current


@pytest.fixture
def generator(tmp_path: Path) -> ReportGenerator:
    db = Database(tmp_path / "eval.db")
    db.migrate()
    return ReportGenerator(PlaybookRepository(db), ROOT / "prompts", ROOT / "datasets")


def _record(
    generator: ReportGenerator, variants: list[str], *, status: str = "completed"
) -> EvalRunRecord:
    available = load_all_variants(generator.prompts_dir)
    run = EvalRunRecord.model_validate(
        {
            "run_id": "fixture-run",
            "suite_name": "default",
            "provider": "mock",
            "model": "mock",
            "metrics_schema_version": METRICS_SCHEMA_VERSION,
            "status": status,
            "config_json": {
                "suite_version": 1,
                "suite_sha256": "a" * 64,
                "variant_hashes": {
                    key: (
                        available[key].content_sha256
                        if key in available
                        else hashlib.sha256(key.encode()).hexdigest()
                    )
                    for key in variants
                },
            },
        }
    )
    generator.repo.upsert_eval_run(run)
    return run


def _row(
    generator: ReportGenerator,
    run: EvalRunRecord,
    variant: str,
    *,
    update_runs_per_task: bool = True,
    **fields: object,
) -> None:
    payload: dict[str, object] = {
        "run_id": run.run_id,
        "variant_id": variant,
        "variant_sha256": run.config_json["variant_hashes"][variant],
        "task_id": load_benchmark_suite(generator.datasets_dir).tasks[0].task_id,
        "trace_json": {"intent_score_source": "missing"},
        **fields,
    }
    if "intent_fulfillment_score" not in fields and isinstance(payload.get("trace_json"), dict):
        trace_dict = payload["trace_json"]
        assert isinstance(trace_dict, dict)
        intent_val = trace_dict.get("intent_score_value")
        if (
            isinstance(intent_val, (int, float))
            and not isinstance(intent_val, bool)
            and 0 <= intent_val <= 1
        ):
            payload["intent_fulfillment_score"] = float(intent_val)
    record = TaskResultRecord.model_validate(payload)
    if update_runs_per_task and record.trial_index >= run.runs_per_task:
        run.runs_per_task = record.trial_index + 1
        with generator.repo.db.connect() as conn:
            conn.execute(
                "UPDATE eval_runs SET runs_per_task = ? WHERE run_id = ?",
                (run.runs_per_task, run.run_id),
            )
    generator.repo.upsert_task_result(record)


def test_engine_report_roundtrip_and_historical_prices(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        db_path=tmp_path / "eval.db",
        model_token_prices={"mock": (2.0, 1.0, 3.0)},
    )
    variants = load_all_variants(generator.prompts_dir)
    suite = load_benchmark_suite(generator.datasets_dir)
    summary = EvalEngine(settings, use_judge=False).run(
        suite,
        {key: variants[key] for key in (BASE, ABLATION)},
        "mock",
        1,
        task_ids=[suite.tasks[0].task_id],
    )
    monkeypatch.setenv("PLAYBOOK_MODEL_TOKEN_PRICES", '{"mock":[200,100,300]}')
    assert Settings().model_token_prices["mock"] == (200.0, 100.0, 300.0)
    paths = generator.generate(output_dir=tmp_path / "reports")
    raw = paths.metrics_json_path.read_text()
    assert raw.endswith("\n") and raw.splitlines()[1].startswith('  "ablation_effects"')
    bundle = RunReportBundle.model_validate_json(raw)
    assert bundle.run_id == summary.run.run_id
    assert bundle.runner_total_tokens == summary.run.total_tokens > 0
    assert bundle.judge_total_tokens == 0
    assert prices_from_run_config(summary.run.config_json, role="runner")["mock"] == (2, 1, 3)
    assert [item.metrics for item in bundle.variants] == summary.variants
    assert bundle.variants[0].metrics.estimated_cost_usd > 0
    assert not any("suite" in warning.lower() for warning in bundle.warnings)
    assert bundle.ablation_effects[0].dimension_codes == ["D1"]
    assert "Ablation marginal impact" in paths.summary_path.read_text()
    assert set(paths.variant_paths) == {BASE, ABLATION}
    variant_text = paths.variant_paths[ABLATION].read_text()
    refs = variants[ABLATION].manifest.evidence_refs
    assert [
        ref.model_dump(exclude={"url", "title"}) for ref in bundle.variants[1].evidence_refs
    ] == [ref.model_dump() for ref in refs]
    assert refs and all(ref.ref_id in variant_text for ref in refs)
    assert "x.com/" not in variant_text
    assert "Mock provider" in variant_text


def test_cli_mock_eval_to_latest_report(tmp_path: Path) -> None:
    runner = CliRunner()
    db = tmp_path / "cli.db"
    task = load_benchmark_suite(ROOT / "datasets").tasks[0].task_id
    result = runner.invoke(
        app,
        [
            "eval",
            "--provider",
            "mock",
            "--variants",
            f"{BASE},{ABLATION}",
            "--db-path",
            str(db),
            "--tasks",
            task,
            "--no-judge",
        ],
    )
    assert result.exit_code == 0, result.output
    out = tmp_path / "reports"
    result = runner.invoke(
        app,
        [
            "report",
            "--run-id",
            "latest",
            "--output",
            str(out),
            "--db-path",
            str(db),
            "--prompts-dir",
            str(ROOT / "prompts"),
            "--datasets-dir",
            str(ROOT / "datasets"),
            "--suite",
            "default",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Top pass@1" in result.output
    run = PlaybookRepository(Database(db)).get_latest_eval_run()
    assert run is not None
    path = out / run.run_id
    assert (path / "summary.md").is_file()
    assert (
        RunReportBundle.model_validate_json((path / "metrics.json").read_text()).run_id
        == run.run_id
    )
    assert {file.stem for file in (path / "variants").glob("*.md")} == {BASE, ABLATION}


@pytest.mark.parametrize("run_id", ["nonexistent", "latest"])
def test_cli_reports_missing_run_on_stderr(tmp_path: Path, run_id: str) -> None:
    result = CliRunner().invoke(
        app,
        [
            "report",
            "--db-path",
            str(tmp_path / "empty.db"),
            "--run-id",
            run_id,
            "--output",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == 2
    assert "No evaluation run found" in result.stderr
    assert "Traceback" not in result.output
    assert not (tmp_path / "empty.db").exists()
    assert not (tmp_path / "reports").exists()


def test_partial_run_and_unavailable_metrics(generator: ReportGenerator, tmp_path: Path) -> None:
    run = _record(generator, [BASE, ABLATION], status="aborted_budget")
    _row(generator, run, BASE, passed_one_shot=True)
    _row(generator, run, ABLATION, trial_index=1, status="budget_aborted", error_count=1)
    bundle = generator.build()
    base, candidate = bundle.variants
    assert base.metrics.error_rate == 0
    assert base.metrics.total_tokens == candidate.metrics.total_tokens == 0
    assert base.metrics.token_savings_pct is None
    assert candidate.metrics.accuracy_per_1k_tokens == 0
    assert candidate.metrics.cost_per_success_usd is None
    assert candidate.metrics.intent_fulfillment_rate is None
    assert candidate.metrics.judge_coverage_rate == 0
    assert not candidate.baseline_comparable
    assert candidate.metrics.delta_vs_baseline == {}
    assert bundle.ablation_effects[0].delta_error_rate is None
    assert all(
        any(word in w for w in bundle.warnings)
        for word in ("aborted_budget", "baseline_comparable=False")
    )
    paths = generator.write(bundle, tmp_path / "reports")
    variant_text = paths.variant_paths[ABLATION].read_text()
    for name in ("cost_per_success_usd", "intent_fulfillment_rate", "token_savings_pct"):
        assert f"| {name.replace('_', chr(92) + '_')} | N/A |" in variant_text
    assert "aborted" in variant_text


def test_single_variant_without_baseline_and_empty_run(generator: ReportGenerator) -> None:
    run = _record(generator, [ABLATION])
    with pytest.raises(ReportError, match="no task results"):
        generator.build()
    _row(generator, run, ABLATION)
    bundle = generator.build()
    assert bundle.baseline_variant_id is None
    assert not bundle.variants[0].baseline_comparable
    assert len(bundle.recommendations) == 3


def test_frontier_ties_and_ablation_deltas(generator: ReportGenerator) -> None:
    run = _record(generator, [BASE, ABLATION, TIE, DOMINATED, CHEAP])
    for key, tokens, passed in (
        (BASE, 200, True),
        (ABLATION, 100, True),
        (TIE, 100, True),
        (DOMINATED, 300, False),
        (CHEAP, 50, False),
    ):
        _row(generator, run, key, input_tokens=tokens, passed_one_shot=passed)
    bundle = generator.build()
    assert {point.variant_id for point in bundle.pareto_frontier if point.is_pareto_optimal} == {
        ABLATION,
        TIE,
        CHEAP,
    }
    effect = next(effect for effect in bundle.ablation_effects if effect.variant_id == DOMINATED)
    assert effect.baseline_comparable
    assert effect.delta_pass_rate == -1.0
    assert effect.delta_error_rate == 1.0
    assert effect.token_savings_pct == -50.0
    assert bundle.rankings["token_savings_pct"][0] == CHEAP


def test_trace_taxonomy_sanitization_and_escaping(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _record(generator, [BASE])
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-credential")
    _row(
        generator,
        run,
        BASE,
        trace_json={
            "assertion_outcomes": [{"kind": "json_output", "detail": "a|b\nnext", "passed": False}],
            "tool_calls": [{"tool": "read_file", "is_error": True}],
            "judge_status": "error",
            "judge_error": "Authorization: Bearer fixture-credential",
            "final_output": "a|b\n<output> fixture-credential sk-test-123 " + "z" * 500,
            "cache_write_input_tokens": 4,
            "intent_score_source": "missing",
        },
        input_tokens=10,
        cached_input_tokens=2,
        output_tokens=8,
        reasoning_output_tokens=3,
        tool_calls_total=1,
        tool_calls_correct=0,
        error_count=2,
    )
    _row(
        generator,
        run,
        BASE,
        trial_index=1,
        status="timeout",
        error_count=1,
        error_message="time|out\nretry",
    )
    _row(generator, run, BASE, trial_index=2, status="budget_aborted", error_count=1)
    _row(generator, run, BASE, trial_index=3, status="error", error_count=1)
    bundle = generator.build()
    variant = bundle.variants[0]
    assert variant.failure_taxonomy == {
        "assertion_failure": 1,
        "tool_error": 1,
        "judge_error": 1,
        "timeout": 1,
        "budget_aborted": 1,
        "runner_error": 1,
    }
    assert len(variant.failure_excerpts) == 4
    assert variant.token_breakdown.cache_write_input_tokens == 4
    assert variant.token_breakdown.uncached_input_tokens == 4
    assert variant.token_breakdown.reasoning_output_tokens == 3
    output = variant.failure_excerpts[0].output_excerpt
    assert output is not None and len(output) == 400
    paths = generator.write(bundle, tmp_path / "reports")
    text = paths.variant_paths[BASE].read_text()
    assert r"a\|b<br>next" in text
    assert r"time\|out<br>retry" in text
    assert "&lt;output&gt;" in text
    for output in (text, paths.metrics_json_path.read_text()):
        assert "fixture-credential" not in output
        assert "sk-test-123" not in output
        assert "[redacted]" in output or r"\[redacted\]" in output


def test_manifest_drift_missing_variant_and_unknown_task(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE, ABLATION, TIE])
    _row(generator, run, BASE, task_id="retired_task")
    _row(
        generator,
        run,
        BASE,
        task_id="retired_with_category",
        trace_json={"category": "code_edit", "intent_score_source": "missing"},
    )
    _row(generator, run, ABLATION)
    _row(generator, run, TIE)
    copy = tmp_path / "prompts"
    shutil.copytree(generator.prompts_dir, copy)
    variants = load_all_variants(copy)
    variants[ABLATION].manifest_path.unlink()
    manifest = variants[BASE].manifest
    path = variants[BASE].manifest_path.parent / manifest.template_file
    path.write_text(path.read_text() + "\nUpdated.\n")
    variants[TIE].manifest_path.write_text("invalid: true")
    bundle = ReportGenerator(generator.repo, copy, generator.datasets_dir).build()
    base, missing, invalid = bundle.variants
    assert base.manifest_available and not base.manifest_hash_matches
    assert base.token_breakdown.static_prompt_estimated_tokens is None
    assert not missing.manifest_available and not missing.manifest_hash_matches
    assert not invalid.manifest_available and not invalid.manifest_hash_matches
    assert "unknown" in base.metrics.by_category
    assert "code_edit" in base.metrics.by_category
    assert not base.evidence_refs
    assert all(
        any(word in w for w in bundle.warnings)
        for word in (
            "hash differs",
            "manifest missing",
            "SHA-256 differs",
            "Category is unknown",
        )
    )


@pytest.mark.parametrize("unsafe", ["../outside", "bad/name", r"bad\name"])
def test_rejects_unsafe_report_ids(generator: ReportGenerator, tmp_path: Path, unsafe: str) -> None:
    output = tmp_path / "reports"
    with pytest.raises(ReportError, match="Unsafe run ID"):
        generator.generate(unsafe, output)
    run = _record(generator, [unsafe])
    _row(generator, run, unsafe)
    with pytest.raises(ReportError, match="Unsafe variant ID"):
        generator.generate("latest", output)
    bad_run = run.model_copy(update={"run_id": unsafe, "started_at": "9999-01-01"})
    generator.repo.upsert_eval_run(bad_run)
    with pytest.raises(ReportError, match="Unsafe run ID"):
        generator.generate("latest", output)
    assert not output.exists()


def test_latest_tiebreak_and_symlink_output(generator: ReportGenerator, tmp_path: Path) -> None:
    run = _record(generator, [BASE])
    newer = run.model_copy(update={"run_id": "new-in-same-timestamp"})
    generator.repo.upsert_eval_run(newer)
    _row(generator, newer, BASE)
    output = tmp_path / "reports"
    output.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (output / newer.run_id).symlink_to(outside, target_is_directory=True)
    with pytest.raises(ReportError, match="symbolic link"):
        generator.generate(output_dir=output)
    assert not list(outside.iterdir())


def test_nonstandard_baseline_uses_recorded_order_and_categories(
    generator: ReportGenerator,
) -> None:
    first, second = "baseline_z_v1", "baseline_a_v1"
    run = _record(generator, [first, second, ABLATION])
    run.config_json["variant_categories"] = {first: "baseline", second: "baseline"}
    run.total_tokens = 180
    generator.repo.upsert_eval_run(run)
    _row(generator, run, first, input_tokens=100, passed_one_shot=True)
    _row(generator, run, second, input_tokens=40, passed_one_shot=True)
    _row(
        generator,
        run,
        ABLATION,
        input_tokens=30,
        passed_one_shot=True,
        trace_json={
            "judge_usage": {"input_tokens": 7, "output_tokens": 3},
            "judge_status": "ok",
            "intent_score_source": "judge",
            "intent_score_value": 0.8,
        },
    )
    bundle = generator.build()
    assert bundle.baseline_variant_id == first
    assert bundle.runner_total_tokens == 170
    assert bundle.judge_total_tokens == 10
    assert bundle.variants[-1].metrics.token_savings_pct == 70
    assert bundle.variants[-1].metrics.intent_fulfillment_rate == 0.8


def _report_cli(generator: ReportGenerator, output: Path, *extra: str) -> Result:
    return CliRunner().invoke(
        app,
        [
            "report",
            "--db-path",
            str(generator.repo.db.db_path),
            "--output",
            str(output),
            "--prompts-dir",
            str(generator.prompts_dir),
            "--datasets-dir",
            str(generator.datasets_dir),
            *extra,
        ],
    )


def test_report_preserves_delete_journal_and_database_bytes(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    db_path = generator.repo.db.db_path
    with sqlite3.connect(db_path, isolation_level=None) as conn:
        assert conn.execute("PRAGMA journal_mode = DELETE").fetchone() == ("delete",)
    conn.close()
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    result = _report_cli(generator, tmp_path / "reports")

    assert result.exit_code == 0, result.output
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before
    with generator.repo.db.connect_readonly() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"


def test_report_reads_consistent_run_and_trials(
    generator: ReportGenerator, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = generator.repo.db.db_path
    original = PlaybookRepository.get_latest_eval_run

    def read_run_then_write_trial(repo: PlaybookRepository) -> EvalRunRecord | None:
        saved = original(repo)
        _row(generator, run, BASE, trial_index=1, input_tokens=100)
        return saved

    with closing(sqlite3.connect(db_path)) as writer:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        run = _record(generator, [BASE])
        _row(generator, run, BASE)
        assert db_path.with_suffix(".db-wal").is_file()
        with closing(sqlite3.connect(f"{db_path.as_uri()}?immutable=1", uri=True)) as archive:
            assert archive.execute("SELECT COUNT(*) FROM eval_runs").fetchone() == (0,)
        monkeypatch.setattr(PlaybookRepository, "get_latest_eval_run", read_run_then_write_trial)
        output = tmp_path / "reports"
        result = _report_cli(generator, output)

    assert result.exit_code == 0, result.output
    bundle = RunReportBundle.model_validate_json((output / run.run_id / "metrics.json").read_text())
    assert bundle.variants[0].metrics.trials_total == 1
    assert bundle.runner_total_tokens == bundle.total_tokens == 0
    assert len(generator.repo.list_task_results(run.run_id)) == 2


def test_report_preserves_closed_wal_archive(generator: ReportGenerator, tmp_path: Path) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    db_path = generator.repo.db.db_path
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    archive = tmp_path / "archive"
    archive.mkdir()
    db_path = db_path.rename(archive / db_path.name)
    generator.repo = PlaybookRepository(Database(db_path))
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert sorted(path.name for path in archive.iterdir()) == ["eval.db"]

    archive.chmod(0o555)
    try:
        result = _report_cli(generator, tmp_path / "reports", "--immutable-db")
    finally:
        archive.chmod(0o755)

    assert result.exit_code == 0, result.output
    assert sorted(path.name for path in archive.iterdir()) == ["eval.db"]
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


def test_live_report_keeps_consistent_snapshot_even_without_initial_wal_sidecars(
    generator: ReportGenerator, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    db_path = generator.repo.db.db_path
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
    assert not db_path.with_suffix(".db-wal").exists()
    assert not db_path.with_suffix(".db-shm").exists()

    original = PlaybookRepository.get_latest_eval_run

    def read_run_then_commit_second_trial(repo: PlaybookRepository) -> EvalRunRecord | None:
        saved = original(repo)
        _row(generator, run, BASE, trial_index=1, input_tokens=100)
        return saved

    monkeypatch.setattr(
        PlaybookRepository, "get_latest_eval_run", read_run_then_commit_second_trial
    )
    output = tmp_path / "reports"
    result = _report_cli(generator, output)

    assert result.exit_code == 0, result.output
    bundle = RunReportBundle.model_validate_json((output / run.run_id / "metrics.json").read_text())
    assert bundle.variants[0].metrics.trials_total == 1
    assert bundle.runner_total_tokens == 0
    assert len(generator.repo.list_task_results(run.run_id)) == 2


def test_report_does_not_rank_trials_all_interrupted_by_budget(
    generator: ReportGenerator,
) -> None:
    run = _record(generator, [BASE, ABLATION], status="aborted_budget")
    _row(generator, run, BASE, status="budget_aborted", error_count=1, input_tokens=500)
    _row(generator, run, ABLATION, status="budget_aborted", error_count=1, input_tokens=400)

    bundle = generator.build()

    assert bundle.runner_total_tokens == 900
    assert not any(variant.cross_variant_comparable for variant in bundle.variants)
    assert not any(bundle.rankings.values())
    assert not bundle.pareto_frontier and not bundle.recommendations
    assert bundle.recommended_playbook is None
    assert any("All recorded trials were interrupted" in warning for warning in bundle.warnings)


def test_partial_candidate_cannot_dominate_full_baseline(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE, ABLATION], status="aborted_budget")
    for trial in range(3):
        _row(generator, run, BASE, trial_index=trial, input_tokens=100, passed_one_shot=True)
    _row(generator, run, ABLATION, input_tokens=140, passed_one_shot=True)

    bundle = generator.build()
    base, candidate = bundle.variants
    assert base.metrics.total_tokens == 300
    assert candidate.metrics.total_tokens == 140
    assert base.metrics.one_shot_pass_rate == candidate.metrics.one_shot_pass_rate == 1
    assert base.cross_variant_comparable and base.baseline_comparable
    assert not candidate.cross_variant_comparable and not candidate.baseline_comparable
    assert [(point.variant_id, point.is_pareto_optimal) for point in bundle.pareto_frontier] == [
        (BASE, True)
    ]
    assert bundle.rankings["one_shot_pass_rate"] == [BASE]
    assert {item.variant_id for item in bundle.recommendations} == {BASE}
    paths = generator.write(bundle, tmp_path / "reports")
    assert paths.variant_paths[ABLATION].is_file()
    candidate_rows = paths.summary_path.read_text().splitlines()
    assert any(line.endswith("| False | N/A |") for line in candidate_rows)


@pytest.mark.parametrize("candidate_trial", [0, 1])
def test_cohort_without_baseline(
    generator: ReportGenerator, tmp_path: Path, candidate_trial: int
) -> None:
    run = _record(generator, [ABLATION, TIE], status="aborted_budget")
    _row(generator, run, ABLATION)
    _row(generator, run, TIE, trial_index=candidate_trial)

    result = _report_cli(generator, tmp_path / "reports")
    assert result.exit_code == 0, result.output
    bundle = generator.build()
    if candidate_trial:
        assert not any(bundle.rankings.values())
        assert not bundle.pareto_frontier
        assert not bundle.recommendations
        assert not any(item.cross_variant_comparable for item in bundle.variants)
        assert "Top pass@1" in result.output and "N/A" in result.output
        assert (
            "Variants cover different (task_id, trial_index) sets; "
            "rankings, frontier, and recommendations are omitted."
        ) in bundle.warnings
    else:
        assert set(bundle.rankings["one_shot_pass_rate"]) == {ABLATION, TIE}
        assert all(item.cross_variant_comparable for item in bundle.variants)
        assert not any(item.baseline_comparable for item in bundle.variants)


def test_output_excerpt_redacts_absolute_eval_workspace(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    _row(
        generator,
        run,
        BASE,
        passed_one_shot=True,
        trace_json={
            "final_output": (
                "Created [memo](/private/var/folders/test-user/T/playbook-eval-fixture/memo.txt). "
                "See `file:///tmp/playbook-eval-another/result.txt`."
            ),
            "intent_score_source": "missing",
        },
    )
    paths = generator.generate(output_dir=tmp_path / "reports")
    for path in (paths.metrics_json_path, paths.variant_paths[BASE]):
        artifact = path.read_text()
        assert "test-user" not in artifact and "playbook-eval-" not in artifact
        assert "sandbox" in artifact and "/memo.txt" in artifact and "/result.txt" in artifact


@pytest.mark.parametrize(
    ("excerpt", "secret"),
    [
        ("client --api-key fixture-only-value", "fixture-only-value"),
        ('{\n  "access_token":\n    "multiline-secret-value"\n}', "multiline-secret-value"),
        ("client --api_key='fixture key with spaces'", "fixture key with spaces"),
        ('client --token="fixture \\"quoted\\" token"', "quoted"),
        ('client --access-token "access-secret-fixture"', "access-secret-fixture"),
        ("client --secret=other-fixture-secret", "other-fixture-secret"),
        ("client --password other-fixture-password", "other-fixture-password"),
        ("client --auth-token=auth-fixture", "auth-fixture"),
        ('client -H "Authorization: Custom header-fixture"', "header-fixture"),
        ("client --header='Authorization: Basic header-fixture'", "header-fixture"),
        ("refresh_token:\n  yaml-fixture-value", "yaml-fixture-value"),
        ("access_token: |\n  yaml-literal-secret\nnext: retained", "yaml-literal-secret"),
        (
            "access_token:\n  |\n    next-line-literal-secret\nnext: retained",
            "next-line-literal-secret",
        ),
        (
            "access_token:\n# issued locally\n  |\n    fixturevalue\nnext: retained",
            "fixturevalue",
        ),
        ("api_key: !!str |-\n  fixturevalue\nnext: retained", "fixturevalue"),
        (
            "Config failed:\naccess_token:\n# issued locally\n"
            "  |\n    fixturevalue\nnext: retained",
            "fixturevalue",
        ),
        (
            "Config failed:\napi_key: !!str |-\n  fixturevalue\nnext: retained",
            "fixturevalue",
        ),
        (
            "```yaml\napi_key: !!str\n  fixturevalue\nnext: retained\n```",
            "fixturevalue",
        ),
        (
            "Error: [invalid\napi_key: !!str\n  fixturevalue\nnext: retained",
            "fixturevalue",
        ),
        ("PASSWORD=first,second", "second"),
        ("Config error: expected {\nPASSWORD=first,second", "second"),
        ("client --password first,second", "second"),
        ('client --password "first"second', "second"),
        ('client --password first"second"', "second"),
        ("client --password 'first'\"second\"third --user retained-user", "third"),
        ("client '--password' 'fixtureTail' --user retained-user", "fixtureTail"),
        ('client "--password" "fixtureTail" --user retained-user', "fixtureTail"),
        ("curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -H 'Expect:' -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -Zsu fixture:fixtureTail https://example.com", "fixtureTail"),
        ("+ curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ('LC_ALL="C" curl -u fixture:fixtureTail https://example.com', "fixtureTail"),
        ("2>/dev/null curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ("> errors.log curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ('2>"errors.log" curl -u fixture:fixtureTail https://example.com', "fixtureTail"),
        ("curl -u 2>/dev/null fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl>errors.log -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -u>errors.log fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -u <input>output fixture:fixtureTail https://example.com", "fixtureTail"),
        ("if curl -u fixture:fixtureTail https://example.com; then echo ok; fi", "fixtureTail"),
        ("if ! curl -u fixture:fixtureTail https://example.com; then echo fail; fi", "fixtureTail"),
        ("curl --proxy user:fixtureTail@proxy.example https://example.com", "fixtureTail"),
        ("curl --proxy :fixtureTail@proxy.example https://example.com", "fixtureTail"),
        ("curl -x user:fixtureTail@proxy.example https://example.com", "fixtureTail"),
        ("curl --proxy=user:fixtureTail@proxy.example https://example.com", "fixtureTail"),
        (
            "cmd: 'curl -u fixture:fixtureTail https://example.com'\nstatus: retained-status",
            "fixtureTail",
        ),
        (
            "cmd: 'curl -b ''session=fixtureTail'' https://example.com'\nstatus: retained-status",
            "fixtureTail",
        ),
        ("Run `curl -u fixture:fixtureTail https://example.com` to verify.", "fixtureTail"),
        ("Check ``curl -b 'session=fixtureTail' https://example.com`` now.", "fixtureTail"),
        ("Run ```curl -u fixture:fixtureTail https://example.com``` to verify.", "fixtureTail"),
        ("Run ````curl -u fixture:fixtureTail https://example.com```` to verify.", "fixtureTail"),
        ("Run `curl -u fixture:fixtureTrace\nhttps://example.com` to verify.", "fixtureTrace"),
        ("Run `curl -u\nfixture:fixtureTrace https://example.com` to verify.", "fixtureTrace"),
        ("```curl -u fixture:fixtureTrace\nhttps://example.com```", "fixtureTrace"),
        (
            "```sh\necho ok\n```\nRun `curl -u\nfixture:fixtureFence https://example.com`",
            "fixtureFence",
        ),
        (
            "~~~sh\r\necho ok\r\n~~~\r\nRun `curl -u\r\nfixture:fixtureFence https://example.com`",
            "fixtureFence",
        ),
        (
            "```markdown\nRun `curl -u\nfixture:fixtureFence https://example.com`\n```",
            "fixtureFence",
        ),
        ("curl --pass fixtureTail https://example.com", "fixtureTail"),
        ("curl --pass=fixtureTail https://example.com", "fixtureTail"),
        ("curl --proxy-pass fixtureTail https://example.com", "fixtureTail"),
        ("curl -E client.pem:fixtureTail https://example.com", "fixtureTail"),
        ("2>&1 curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ("2> /dev/null curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        ("env -S 'curl -u fixture:fixtureTail https://example.com'", "fixtureTail"),
        ("time -o times.log curl -u fixture:fixtureTail https://example.com", "fixtureTail"),
        (
            "time --unknown-opt times.log curl -u fixture:fixtureTail https://example.com",
            "fixtureTail",
        ),
        (
            "time --unknown-opt='curl -u fixture:fixtureTail' echo ok",
            "fixtureTail",
        ),
        ("sh -c 'client --password fixtureTail --user retained-user'", "fixtureTail"),
        ("bash -cx 'client --password fixtureTail --user retained-user'", "fixtureTail"),
        ("bash --rcfile /dev/null -c 'curl -u fixture:fixtureTail'", "fixtureTail"),
        ("bash --unknown-opt /dev/null -c 'curl -u fixture:fixtureTail'", "fixtureTail"),
        ("bash -Q 'curl -u fixture:fixtureTail https://example.com'", "fixtureTail"),
        (
            '{"argv":["curl","--proxy","user:fixtureTail@proxy.example","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            '{"argv":["curl","--proxy",":fixtureTail@proxy.example","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            '{"argv":["curl","--pass","fixtureTail","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (_nested_sh_c(5, "client --password fixtureTail"), "fixtureTail"),
        (
            '{"argv":["env","-S","curl -u fixture:fixtureTail https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            '{"argv":["bash","-cx","client --password fixtureTail"],"status":"retained-status"}',
            "fixtureTail",
        ),
        ('curl "https://example.com?a=1&b=2" -u fixture:fixtureTail', "fixtureTail"),
        ("client --backend curl --password fixtureTail --user retained-user", "fixtureTail"),
        ("curl -su fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -sSufixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -sSLb 'session=fixtureTail' https://example.com", "fixtureTail"),
        ("curl --user fixture:fixtureTail https://example.com", "fixtureTail"),
        ("curl -b 'session=fixtureTail' https://example.com", "fixtureTail"),
        ("curl -ufixture:fixtureTail https://example.com", "fixtureTail"),
        (
            '{"argv":["curl","-u","fixture:fixtureTail","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            '{"argv":["env","curl","-u","fixture:fixtureTail","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            '{"argv":["sh","-c","client --password fixtureTail"],"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            'Tool failed with {"argv":["curl","-u","fixture:fixtureTail","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            'Tool failed with {"argv":["curl","-su","fixture:fixtureTail","https://example.com"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            "argv:\n  - curl\n  - -u\n  - fixture:fixtureTail\noutput: " + "a" * 70_000,
            "fixtureTail",
        ),
        (
            "Tool failed with " + "[" * 10_000 + '"fixtureTail"' + "]" * 10_000,
            "fixtureTail",
        ),
        (
            "Tool failed\nargv: [client, --password, fixtureTail, --user, retained-user]",
            "fixtureTail",
        ),
        (
            "Tool failed\nargv:\n  - client\n  - --password\n  - fixtureTail\n  - --user\n"
            "  - retained-user",
            "fixtureTail",
        ),
        ("client --password\\\n    fixtureTail\nnext: retained", "fixtureTail"),
        ("client --password \\\n    fixtureTail\nnext: retained", "fixtureTail"),
        ("client --password \\\r\n  \\\r\n    fixtureTail --user retained-user", "fixtureTail"),
        ("client --password first\\\nfixtureTail\nnext: retained", "fixtureTail"),
        ('client --password "first\nfixtureTail"\nnext: retained', "fixtureTail"),
        ("client --password 'first\nfixtureTail'suffix\nnext: retained", "fixtureTail"),
        (
            '{"argv":["client","--password","fixtureTail","--user","retained-user"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            '{"argv":["client","--password=first fixtureTail","--user","retained-user"],'
            '"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            'Error: {"argv":["client","--password","fixtureTail"],"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            'Error: {"argv":["client","--password=first fixtureTail"],"status":"retained-status"}',
            "fixtureTail",
        ),
        (
            "Tool failed\nargv: ['client', '--password', 'first''fixtureTail', '--user', "
            "'retained-user']",
            "fixtureTail",
        ),
        ('{"cmd": "client --password first,second", "status": "retained-status"}', "second"),
        (
            '{"cmd": "client --password \\"first fixtureTail\\"", "status": "retained-status"}',
            "fixtureTail",
        ),
        (
            '{"cmd": "client --password \\"first \\\\\\"inner\\\\\\" fixtureTail\\"", '
            '"status": "retained-status"}',
            "fixtureTail",
        ),
        (
            json.dumps(
                {
                    "cmd": r"client --password first\ fixtureTail",
                    "status": "retained-status",
                }
            ),
            "fixtureTail",
        ),
        (
            json.dumps(
                {
                    "cmd": "client --password 'first\"fixtureTail'",
                    "status": "retained-status",
                }
            ),
            "fixtureTail",
        ),
        ("{api_key: fixturevalue, status: retained-status}", "fixturevalue"),
        (
            '{"api_key": 12345, "status": "retained-status"}',
            "12345",
        ),
        (
            '{"api_key": "fixturevalue", "status": "retained-status"}',
            "fixturevalue",
        ),
        (
            'Error: {"api_key": "fixturevalue", "status": "retained-status"}',
            "fixturevalue",
        ),
        ("api_key: >-\n  yaml-folded-secret\nnext: retained", "yaml-folded-secret"),
        ("api_key:\n  >-\n    next-line-folded-secret\nnext: retained", "next-line-folded-secret"),
        (
            "service:\n  secret_key: >-2 # note\n    folded-val\n\n  next: retained",
            "folded-val",
        ),
        ("- token: |2-\r\n    sequence-val\r\n  next: retained", "sequence-val"),
    ],
)
def test_failure_excerpt_redacts_credentials_without_environment(
    generator: ReportGenerator, tmp_path: Path, excerpt: str, secret: str
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE, status="error", error_count=1, error_message=excerpt)
    _row(
        generator,
        run,
        BASE,
        trial_index=1,
        passed_one_shot=True,
        trace_json={"final_output": excerpt, "intent_score_source": "missing"},
    )
    paths = generator.generate(output_dir=tmp_path / "reports")
    for path in (paths.variant_paths[BASE], paths.metrics_json_path):
        artifact = path.read_text()
        assert secret not in artifact
        assert "redacted" in artifact
        if "next: retained" in excerpt:
            assert "next: retained" in artifact
        if "retained-status" in excerpt:
            assert "retained-status" in artifact
        if "retained-user" in excerpt:
            assert "retained-user" in artifact
    if excerpt.startswith('{"api_key"'):
        bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
        variant = bundle.variants[0]
        assert variant.failure_excerpts[0].error_message is not None
        assert variant.success_excerpts[0].output_excerpt is not None
        assert json.loads(variant.failure_excerpts[0].error_message) == {
            "api_key": "[redacted]",
            "status": "retained-status",
        }
        assert json.loads(variant.success_excerpts[0].output_excerpt) == {
            "api_key": "[redacted]",
            "status": "retained-status",
        }
    if excerpt == "{api_key: fixturevalue, status: retained-status}":
        bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
        variant = bundle.variants[0]
        assert variant.failure_excerpts[0].error_message is not None
        assert variant.success_excerpts[0].output_excerpt is not None
        assert yaml.safe_load(variant.failure_excerpts[0].error_message) == {
            "api_key": "[redacted]",
            "status": "retained-status",
        }
        assert yaml.safe_load(variant.success_excerpts[0].output_excerpt) == {
            "api_key": "[redacted]",
            "status": "retained-status",
        }
    if excerpt.startswith('{"argv"'):
        bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
        variant = bundle.variants[0]
        assert variant.failure_excerpts[0].error_message is not None
        assert variant.success_excerpts[0].output_excerpt is not None
        if '"-S"' in excerpt:
            expected_argv = {
                "argv": ["env", "-S", "curl [redacted] https://example.com"],
                "status": "retained-status",
            }
        elif '"env"' in excerpt:
            expected_argv = {
                "argv": ["env", "curl", "-u", "[redacted]", "https://example.com"],
                "status": "retained-status",
            }
        elif '"bash"' in excerpt:
            expected_argv = {
                "argv": ["bash", "-cx", "client [redacted]"],
                "status": "retained-status",
            }
        elif '"sh"' in excerpt:
            expected_argv = {
                "argv": ["sh", "-c", "client [redacted]"],
                "status": "retained-status",
            }
        elif '"curl"' in excerpt:
            flag = (
                "--proxy" if '"--proxy"' in excerpt else "--pass" if '"--pass"' in excerpt else "-u"
            )
            expected_argv = {
                "argv": ["curl", flag, "[redacted]", "https://example.com"],
                "status": "retained-status",
            }
        elif "--password=" in excerpt:
            expected_argv = {
                "argv": ["client", "[redacted]", "--user", "retained-user"],
                "status": "retained-status",
            }
        else:
            expected_argv = {
                "argv": ["client", "--password", "[redacted]", "--user", "retained-user"],
                "status": "retained-status",
            }
        assert json.loads(variant.failure_excerpts[0].error_message) == expected_argv
        assert json.loads(variant.success_excerpts[0].output_excerpt) == expected_argv
    if excerpt.startswith('{"cmd"'):
        bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
        variant = bundle.variants[0]
        assert variant.failure_excerpts[0].error_message is not None
        assert variant.success_excerpts[0].output_excerpt is not None
        assert json.loads(variant.failure_excerpts[0].error_message) == {
            "cmd": "client [redacted]",
            "status": "retained-status",
        }
        assert json.loads(variant.success_excerpts[0].output_excerpt) == {
            "cmd": "client [redacted]",
            "status": "retained-status",
        }
    if "first" in excerpt and ("second" in excerpt or "fixtureTail" in excerpt):
        bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
        serialized_without_playbook = json.dumps(
            bundle.model_dump(exclude={"recommended_playbook"})
        )
        for artifact in (paths.variant_paths[BASE].read_text(), serialized_without_playbook):
            assert "first" not in artifact
            assert "second" not in artifact
            assert "fixtureTail" not in artifact
            if "retained-user" in excerpt:
                assert "retained-user" in artifact


def test_cost_recommendation_uses_prices_outside_token_frontier(generator: ReportGenerator) -> None:
    run = _record(generator, [BASE, ABLATION])
    run.config_json["effective_role_prices"] = {
        "runner": {"model": run.model, "prices": [2.5, 0.25, 15.0]}
    }
    generator.repo.upsert_eval_run(run)
    _row(generator, run, BASE, input_tokens=100, cached_input_tokens=100, passed_one_shot=True)
    _row(generator, run, ABLATION, output_tokens=90, passed_one_shot=True)

    bundle = generator.build()
    assert [item.metrics.estimated_cost_usd for item in bundle.variants] == [0.000025, 0.001350]
    assert [point.variant_id for point in bundle.pareto_frontier if point.is_pareto_optimal] == [
        ABLATION
    ]
    assert {item.scenario: item.variant_id for item in bundle.recommendations} == {
        "high_accuracy": BASE,
        "balanced": ABLATION,
        "cost_sensitive": BASE,
    }


def test_failed_atomic_exchange_keeps_entire_previous_directory(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _record(generator, [BASE, ABLATION])
    _row(generator, run, BASE)
    _row(generator, run, ABLATION)
    output = tmp_path / "reports"
    bundle = generator.build()
    paths = generator.write(bundle, output)
    removed_variant = paths.variant_paths[ABLATION]
    assert removed_variant.is_file()
    old_inode = paths.run_dir.stat().st_ino
    old = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in paths.run_dir.rglob("*")
        if path.is_file()
    }
    new = bundle.model_copy(
        update={
            "generated_at": "2040-01-01T00:00:00Z",
            "variants": [bundle.variants[0]],
        }
    )

    def fail_exchange(staged: Path, target: Path) -> None:
        assert staged.is_dir()
        assert target == paths.run_dir and target.stat().st_ino == old_inode
        assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in old} == old
        raise OSError("fixture: publishing interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(report_generator, "_exchange_report_directories", fail_exchange)
        with pytest.raises(OSError, match="publishing interrupted"):
            generator.write(new, output)

    assert paths.run_dir.stat().st_ino == old_inode
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in old} == old
    assert list(output.iterdir()) == [paths.run_dir]
    timestamp = json.loads(paths.metrics_json_path.read_text())["generated_at"]
    assert timestamp == bundle.generated_at and timestamp in paths.summary_path.read_text()
    generator.write(new, output)
    assert not removed_variant.exists()
    assert new.generated_at in paths.metrics_json_path.read_text()
    assert new.generated_at in paths.summary_path.read_text()


@pytest.mark.parametrize(
    "relative",
    [
        "review-notes.txt",
        "variants/notes.txt",
        "variants/review-notes.md",
        "variants/nested/keep.md",
        "nested/keep.md",
    ],
)
def test_cli_refuses_unrelated_files_in_existing_report(
    generator: ReportGenerator, tmp_path: Path, relative: str
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    output = tmp_path / "reports"
    paths = generator.generate(output_dir=output)
    notes = paths.run_dir / relative
    notes.parent.mkdir(exist_ok=True)
    notes.write_text("user notes")
    old = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in paths.run_dir.rglob("*")
        if path.is_file()
    }

    result = _report_cli(generator, output)

    assert result.exit_code == 2, result.output
    assert "Unexpected report artifact" in result.stderr
    assert notes.read_text() == "user notes"
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in old} == old
    assert list(output.iterdir()) == [paths.run_dir]


@pytest.mark.parametrize(
    "relative",
    [
        "",
        "fixture-run/variants",
        "fixture-run/summary.md",
        "fixture-run/metrics.json",
        f"fixture-run/variants/{BASE}.md",
        "fixture-run/variants/stale.md",
        "fixture-run/variants/unrelated",
    ],
)
def test_publication_rejects_symlink_destinations_before_mutating(
    generator: ReportGenerator, tmp_path: Path, relative: str
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    output = tmp_path / "reports"
    target = output / relative
    outside = tmp_path / "missing-target"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(outside)

    with pytest.raises(ReportError, match="symbolic link"):
        generator.generate(output_dir=output)

    assert target.is_symlink()
    assert not outside.exists()
    assert not list(output.glob(".report-*"))


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        '["private-trace-fixture"]',
        '{"assertion_outcomes":null}',
        '{"tool_calls":"private-trace-fixture"}',
        '{"judge_usage":[]}',
        '{"judge_usage":{"input_tokens":"82","output_tokens":3}}',
        '{"judge_usage":{"input_tokens":true,"output_tokens":3}}',
        '{"judge_usage":{"input_tokens":5,"cached_input_tokens":10}}',
        '{"judge_usage":{"input_tokens":5,"unknown_field":1}}',
        '{"intent_score_value":"private-trace-fixture"}',
    ],
)
def test_cli_rejects_malformed_historical_trace(
    generator: ReportGenerator, tmp_path: Path, raw: str
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE, task_id="corrupt-task", trial_index=7)
    with generator.repo.db.connect() as conn:
        conn.execute("UPDATE task_results SET trace_json = ?", (raw,))

    result = _report_cli(generator, tmp_path / "reports")

    assert result.exit_code == 2, result.output
    for text in (run.run_id, BASE, "corrupt-task", "trial 7"):
        assert text in result.stderr
    assert "private-trace-fixture" not in result.stderr
    assert raw not in result.stderr
    assert "Traceback" not in result.stderr


def test_cli_rejects_invalid_trial_fields_without_exposing_values(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE, task_id="corrupt-task", trial_index=7)
    with generator.repo.db.connect() as conn:
        conn.execute("UPDATE task_results SET status = 'private-status-fixture'")

    result = _report_cli(generator, tmp_path / "reports")

    assert result.exit_code == 2, result.output
    for text in (run.run_id, BASE, "corrupt-task", "trial 7"):
        assert text in result.stderr
    assert "private-status-fixture" not in result.stderr


@pytest.mark.parametrize("cache_write", [25, 6, True, -1, "private-token-fixture", None])
def test_cli_rejects_invalid_historical_token_subsets(
    generator: ReportGenerator, tmp_path: Path, cache_write: object
) -> None:
    run = _record(generator, [BASE])
    _row(
        generator,
        run,
        BASE,
        task_id="bad-usage",
        trial_index=7,
        input_tokens=10,
        cached_input_tokens=5 if cache_write == 6 else 0,
        output_tokens=1,
        reasoning_output_tokens=15 if cache_write == 25 else 1,
        trace_json={"cache_write_input_tokens": cache_write},
    )

    result = _report_cli(generator, tmp_path / "reports")

    assert result.exit_code == 2, result.output
    for field in (run.run_id, BASE, "bad-usage", "trial 7", "cache_write_input_tokens"):
        assert field in result.stderr
    if cache_write == 25:
        assert "reasoning_output_tokens > output_tokens" in result.stderr
    assert "private-token-fixture" not in result.stderr


def test_report_includes_bounded_sanitized_success_excerpts(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE, ABLATION])
    for index, category in enumerate(
        (
            "code_edit",
            "code_edit",
            "code_edit",
            "long_context",
            "error_boundary",
            "subagent_delegation",
        )
    ):
        _row(
            generator,
            run,
            BASE,
            task_id=f"task-{0 if category == 'code_edit' else index}",
            trial_index=index,
            passed_one_shot=True,
            input_tokens=10,
            output_tokens=3,
            latency_ms=42,
            turns=2,
            tool_calls_total=1,
            tool_calls_correct=1,
            trace_json={
                "category": category,
                "final_output": (
                    "api_key: >-\n  fixture-success-secret\nResult | <b>[ok]</b> " + "x" * 500
                ),
                "tool_calls": [{"tool": "lookup | --token fixture-tool-secret"}],
                "judge_status": "ok",
                "intent_score_source": "judge",
                "intent_score_value": 0.75,
            },
        )
    _row(generator, run, ABLATION)

    paths = generator.generate(output_dir=tmp_path / "reports")
    raw = paths.metrics_json_path.read_text()
    bundle = RunReportBundle.model_validate_json(raw)
    passing, failing = bundle.variants
    markdown = paths.variant_paths[BASE].read_text()
    section = "### 代表性成功 / Representative success excerpts"
    assert bundle.report_schema_version == "1.5.0"
    assert passing.metrics.one_shot_pass_rate == 1
    assert [(sample.category, sample.trial_index) for sample in passing.success_excerpts] == [
        ("code_edit", 0),
        ("long_context", 3),
        ("error_boundary", 4),
    ]
    sample = passing.success_excerpts[0]
    assert (sample.turns, sample.total_tokens, sample.latency_ms) == (2, 13, 42)
    assert (sample.judge_status, sample.intent_score) == ("ok", 0.75)
    assert sample.tool_calls_summary == {"lookup | [redacted]": 1}
    assert sample.output_excerpt is not None
    assert len(sample.output_excerpt) == 400 and sample.output_excerpt.endswith("…")
    assert section in markdown and r"Result \| &lt;b&gt;\[ok\]&lt;/b&gt;" in markdown
    assert r"lookup \| \[redacted\] x1" in markdown
    for artifact in (raw, markdown):
        assert "fixture-success-secret" not in artifact and "fixture-tool-secret" not in artifact
    assert failing.success_excerpts == []
    assert f"{section}\n\nN/A" in paths.variant_paths[ABLATION].read_text()


@pytest.mark.parametrize(
    "raw", ["{", "[]", '{"suite_version":"private-config-fixture"}', '{"judge_model":4}']
)
def test_cli_rejects_malformed_historical_config(
    generator: ReportGenerator, tmp_path: Path, raw: str
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    with generator.repo.db.connect() as conn:
        conn.execute("UPDATE eval_runs SET config_json = ?", (raw,))

    result = _report_cli(generator, tmp_path / "reports")

    assert result.exit_code == 2, result.output
    assert run.run_id in result.stderr
    assert "private-config-fixture" not in result.stderr


@pytest.mark.parametrize("recorded", ["mismatch", "missing", "version-mismatch", "match"])
def test_only_identical_suite_can_backfill_historical_task_facts(
    generator: ReportGenerator, recorded: str
) -> None:
    run = _record(generator, [BASE])
    current = load_benchmark_suite(generator.datasets_dir)
    if recorded in ("match", "version-mismatch"):
        payload = json.dumps(current.model_dump(mode="json"), sort_keys=True, ensure_ascii=True)
        run.config_json["suite_sha256"] = hashlib.sha256(payload.encode()).hexdigest()
        run.config_json["suite_version"] = current.version + (recorded == "version-mismatch")
    elif recorded == "missing":
        del run.config_json["suite_sha256"]
    generator.repo.upsert_eval_run(run)
    task = current.tasks[0]
    assert task.category == "multi_step_tools"
    # The named task needs tools. A second zero-call trial records its historical score.
    assert task.expected_tools
    _row(generator, run, BASE, task_id=task.task_id, trace_json={})
    if recorded == "match":
        second = next(item for item in current.tasks if item.category == "code_edit")
        _row(
            generator,
            run,
            BASE,
            task_id=second.task_id,
            trace_json={"tool_selection_accuracy": 0.0, "category": "code_edit"},
        )
    else:
        _row(
            generator,
            run,
            BASE,
            task_id="legacy-no-tools",
            trace_json={"tool_selection_accuracy": 1.0, "category": "code_edit"},
        )

    metrics = generator.build().variants[0].metrics

    assert set(metrics.by_category) == {
        "code_edit",
        task.category if recorded == "match" else "unknown",
    }
    assert metrics.by_category["code_edit"].tool_selection_accuracy == (
        0 if recorded == "match" else 1
    )


def test_drifted_suite_does_not_backfill_empty_expected_tools(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    current = yaml.safe_load((generator.datasets_dir / "default.yaml").read_text())
    current["tasks"][0]["expected_tools"] = []
    generator.datasets_dir = tmp_path
    (tmp_path / "default.yaml").write_text(yaml.safe_dump(current))
    task = load_benchmark_suite(tmp_path).tasks[0]
    assert not task.expected_tools
    _row(generator, run, BASE, task_id=task.task_id, trace_json={})
    bundle = generator.build()
    metrics = bundle.variants[0].metrics
    assert set(metrics.by_category) == {"unknown"}
    assert metrics.tool_selection_accuracy is None
    assert metrics.argument_validity_rate is None
    assert metrics.tool_call_accuracy is None
    assert any("tool_selection_accuracy is unavailable" in w for w in bundle.warnings)
    assert any("argument_validity_rate is unavailable" in w for w in bundle.warnings)
    assert any("tool_call_accuracy is unavailable" in w for w in bundle.warnings)


def test_report_renders_verified_poteto_excerpt(generator: ReportGenerator, tmp_path: Path) -> None:
    snapshot = load_snapshot(ROOT / "docs/evidence/poteto-m5.json", "poteto")
    posts = {post.tweet_id: post for post in snapshot.posts}
    generator.repo.upsert_posts([post.to_post("poteto") for post in posts.values()])
    variants = ["opt_cache_layered_v2", "opt_poteto_high_accuracy_v2"]
    run = _record(generator, [BASE, *variants])
    for variant_id in [BASE, *variants]:
        _row(generator, run, variant_id)
    paths = generator.generate(output_dir=tmp_path / "reports")
    bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
    for variant in bundle.variants:
        if variant.variant_id == BASE:
            continue
        markdown = paths.variant_paths[variant.variant_id].read_text()
        refs = [ref for ref in variant.evidence_refs if ref.source_kind == "ingested_tweet"]
        assert len(refs) == (1 if variant.variant_id == variants[0] else 3)
        for ref in refs:
            post = posts[ref.ref_id]
            assert ref.url == post.url == f"https://x.com/poteto/status/{post.tweet_id}"
            assert ref.note in post.text
            assert post.url in markdown and ref.note in markdown


@pytest.mark.parametrize("archive_tables_exist", [True, False])
def test_manifest_evidence_uses_archived_source_urls(
    generator: ReportGenerator,
    tmp_path: Path,
    archive_tables_exist: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copy = tmp_path / "prompts"
    shutil.copytree(generator.prompts_dir, copy)
    generator.prompts_dir = copy
    path = load_all_variants(copy)[ABLATION].manifest_path
    manifest = yaml.safe_load(path.read_text())
    tweet_id, link_id, unsafe_id, original_id = "101", "b" * 64, "c" * 64, "d" * 64
    manifest["evidence_refs"] = [
        {"source_kind": kind, "ref_id": key, "note": "Fixture archive"}
        for kind, key in (
            ("ingested_tweet", tweet_id),
            ("ingested_link", link_id.upper()),
            ("ingested_link", unsafe_id),
            ("ingested_link", original_id),
        )
    ]
    path.write_text(yaml.safe_dump(manifest))
    run = _record(generator, [BASE, ABLATION])
    _row(generator, run, BASE)
    _row(generator, run, ABLATION)
    tweet_url = f"https://x.com/poteto/status/{tweet_id}"
    link_url = "https://example.com/agent(guide)"
    original_url = "https://example.com/original"
    if archive_tables_exist:
        generator.repo.upsert_posts(
            [PostRecord(tweet_id=tweet_id, handle="poteto", url=tweet_url, text="Public fixture")]
        )
        generator.repo.upsert_link(
            LinkRecord(
                url_hash=link_id,
                original_url="https://example.org/redirect",
                resolved_url=link_url,
                title="Guide [v1] | overview",
            ),
            tweet_id=tweet_id,
        )
        generator.repo.upsert_link(
            LinkRecord(url_hash=unsafe_id, original_url="javascript:fixture()")
        )
        generator.repo.upsert_link(LinkRecord(url_hash=original_id, original_url=original_url))
        original = PlaybookRepository.list_task_results

        def read_trials_then_update_link(
            repo: PlaybookRepository, run_id: str, variant_id: str | None = None
        ) -> list[TaskResultRecord]:
            rows = original(repo, run_id, variant_id)
            with generator.repo.db.connect() as conn:
                conn.execute(
                    "UPDATE links SET resolved_url = ? WHERE url_hash = ?",
                    ("https://example.com/updated", link_id),
                )
            return rows

        monkeypatch.setattr(PlaybookRepository, "list_task_results", read_trials_then_update_link)
    else:
        with sqlite3.connect(generator.repo.db.db_path) as conn:
            conn.execute("DROP TABLE posts")
            conn.execute("DROP TABLE links")
        conn.close()

    # Keep the WAL active while the snapshot regression commits a concurrent write.
    with closing(sqlite3.connect(generator.repo.db.db_path)) as writer:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        writer.execute("SELECT COUNT(*) FROM eval_runs").fetchone()
        paths = generator.generate(output_dir=tmp_path / "reports")
    raw = paths.metrics_json_path.read_text()
    markdown = paths.variant_paths[ABLATION].read_text()
    refs = RunReportBundle.model_validate_json(raw).variants[1].evidence_refs
    assert refs[1].ref_id == link_id.upper() and link_id.upper() in markdown
    assert refs[2].url is None
    assert "javascript:" not in markdown and "javascript:" not in raw
    if archive_tables_exist:
        assert [ref.url for ref in refs[:2]] == [tweet_url, link_url]
        assert refs[1].title == "Guide [v1] | overview"
        assert tweet_url in markdown and tweet_url in raw
        assert link_url in raw
        assert refs[3].url == original_url and original_url in markdown
        assert r"[Guide \[v1\] \| overview](https://example.com/agent%28guide%29)" in markdown
    else:
        assert all(ref.url is None for ref in refs)
        assert "N/A" in markdown
    assert "Source URL" in markdown
    assert "x.com/" not in paths.variant_paths[BASE].read_text()


def test_input_token_breakdown_in_mock_run_and_historical_runs(
    tmp_path: Path, generator: ReportGenerator
) -> None:
    db_path = tmp_path / "mock.db"
    settings = Settings(db_path=db_path)
    variants = load_all_variants(ROOT / "prompts")
    suite = load_benchmark_suite(ROOT / "datasets")
    summary = EvalEngine(settings, use_judge=False).run(
        suite,
        {key: variants[key] for key in (BASE, ABLATION)},
        "mock",
        1,
        task_ids=[suite.tasks[0].task_id],
    )
    mock_generator = ReportGenerator(
        PlaybookRepository(Database(db_path)),
        ROOT / "prompts",
        ROOT / "datasets",
    )
    paths = mock_generator.generate(run_id=summary.run.run_id, output_dir=tmp_path / "reports")
    bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
    assert bundle.report_schema_version == "1.5.0"
    for variant in bundle.variants:
        tb = variant.token_breakdown
        assert tb.input_breakdown_source == "estimated"
        assert tb.system_prompt_input_tokens is not None and tb.system_prompt_input_tokens > 0
        assert tb.tool_schema_input_tokens is not None and tb.tool_schema_input_tokens > 0
        assert tb.history_input_tokens is not None and tb.history_input_tokens > 0
        assert (
            tb.system_prompt_input_tokens + tb.tool_schema_input_tokens + tb.history_input_tokens
            == tb.input_tokens
        )
        markdown = paths.variant_paths[variant.variant_id].read_text()
        assert "| Metric | Value | Basis |" in markdown
        assert f"| input\\_tokens | {tb.input_tokens} | estimated |" in markdown
        assert f"| uncached\\_input\\_tokens | {tb.uncached_input_tokens} | derived |" in markdown
        assert f"| output\\_tokens | {tb.output_tokens} | estimated |" in markdown
        assert f"| total\\_tokens | {tb.total_tokens} | derived |" in markdown
        assert (
            f"| system\\_prompt\\_input\\_tokens | {tb.system_prompt_input_tokens} | estimated |"
            in markdown
        )
        assert (
            f"| tool\\_schema\\_input\\_tokens | {tb.tool_schema_input_tokens} | estimated |"
            in markdown
        )
        assert f"| history\\_input\\_tokens | {tb.history_input_tokens} | estimated |" in markdown

    # Historical run without input_token_breakdown marks components unavailable explicitly.
    hist_run = _record(generator, [BASE])
    with generator.repo.db.connect() as conn:
        conn.execute(
            "UPDATE eval_runs SET provider = ?, model = ? WHERE run_id = ?",
            ("openai-api", "gpt-5.4", hist_run.run_id),
        )
    _row(generator, hist_run, BASE, input_tokens=50, output_tokens=10)
    hist_paths = generator.generate(output_dir=tmp_path / "hist_reports")
    hist_bundle = RunReportBundle.model_validate_json(hist_paths.metrics_json_path.read_text())
    hist_tb = hist_bundle.variants[0].token_breakdown
    assert hist_tb.input_breakdown_source == "unavailable"
    assert hist_tb.system_prompt_input_tokens is None
    assert hist_tb.tool_schema_input_tokens is None
    assert hist_tb.history_input_tokens is None
    hist_md = hist_paths.variant_paths[BASE].read_text()
    assert "| input\\_tokens | 50 | measured |" in hist_md
    assert "| uncached\\_input\\_tokens | 50 | derived |" in hist_md
    assert "| output\\_tokens | 10 | measured |" in hist_md
    assert "| total\\_tokens | 60 | derived |" in hist_md
    assert "| system\\_prompt\\_input\\_tokens | N/A | unavailable |" in hist_md
    assert "| tool\\_schema\\_input\\_tokens | N/A | unavailable |" in hist_md
    assert "| history\\_input\\_tokens | N/A | unavailable |" in hist_md


def test_input_token_breakdown_partial_measured_and_mixed_trials(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE, ABLATION])
    # BASE: both trials measured for all 3 components -> source="measured"
    for idx in (0, 1):
        _row(
            generator,
            run,
            BASE,
            trial_index=idx,
            input_tokens=100,
            trace_json={
                "input_token_breakdown": {
                    "source": "measured",
                    "system_prompt_tokens": 30,
                    "tool_schema_tokens": 20,
                    "history_tokens": 40,
                }
            },
        )
    # ABLATION: trial 0 has all 3 estimated, trial 1 only has system_prompt_tokens (Codex-style)
    _row(
        generator,
        run,
        ABLATION,
        trial_index=0,
        input_tokens=80,
        trace_json={
            "input_token_breakdown": {
                "source": "estimated",
                "system_prompt_tokens": 25,
                "tool_schema_tokens": 15,
                "history_tokens": 40,
            }
        },
    )
    _row(
        generator,
        run,
        ABLATION,
        trial_index=1,
        input_tokens=80,
        trace_json={
            "input_token_breakdown": {
                "source": "estimated",
                "system_prompt_tokens": 25,
                "tool_schema_tokens": None,
                "history_tokens": None,
            }
        },
    )

    paths = generator.generate(output_dir=tmp_path / "reports")
    bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
    base_tb, ablation_tb = bundle.variants[0].token_breakdown, bundle.variants[1].token_breakdown
    assert base_tb.input_breakdown_source == "measured"
    assert (
        base_tb.system_prompt_input_tokens,
        base_tb.tool_schema_input_tokens,
        base_tb.history_input_tokens,
    ) == (60, 40, 80)
    assert (
        "| system\\_prompt\\_input\\_tokens | 60 | measured |"
        in paths.variant_paths[BASE].read_text()
    )

    assert ablation_tb.input_breakdown_source == "estimated"
    assert ablation_tb.system_prompt_input_tokens == 50
    assert ablation_tb.tool_schema_input_tokens is None
    assert ablation_tb.history_input_tokens is None
    ablation_md = paths.variant_paths[ABLATION].read_text()
    assert "| system\\_prompt\\_input\\_tokens | 50 | estimated |" in ablation_md
    assert "| tool\\_schema\\_input\\_tokens | N/A | unavailable |" in ablation_md
    assert "| history\\_input\\_tokens | N/A | unavailable |" in ablation_md


@pytest.mark.parametrize(
    "bad_breakdown",
    [
        "not-a-dict",
        {"system_prompt_tokens": 10},
        {"source": "estimated", "history_input_tokens": 82},
        {"source": "guessed", "system_prompt_tokens": 10},
        {"source": "estimated", "system_prompt_tokens": True},
        {"source": "estimated", "tool_schema_tokens": -1},
        {"source": "estimated", "history_tokens": 1.5},
        {
            "source": "measured",
            "system_prompt_tokens": 60,
            "tool_schema_tokens": 50,
            "history_tokens": 10,
        },
    ],
)
def test_cli_rejects_malformed_input_token_breakdown(
    generator: ReportGenerator, tmp_path: Path, bad_breakdown: object
) -> None:
    run = _record(generator, [BASE])
    _row(
        generator,
        run,
        BASE,
        input_tokens=100,
        trace_json={"input_token_breakdown": bad_breakdown},
    )
    result = _report_cli(generator, tmp_path / "reports")
    assert result.exit_code == 2, result.output


def test_cli_rejects_conflicting_run_and_trial_variant_hashes(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    run.config_json["variant_hashes"][BASE] = "0" * 64
    generator.repo.upsert_eval_run(run)

    result = _report_cli(generator, tmp_path / "reports")
    assert result.exit_code == 2, result.output
    assert "Inconsistent prompt hash" in result.stderr

    run.config_json["variant_hashes"] = ["not-a-mapping"]
    generator.repo.upsert_eval_run(run)
    bad_shape = _report_cli(generator, tmp_path / "reports")
    assert bad_shape.exit_code == 2, bad_shape.output

    run.config_json["variant_hashes"] = None
    generator.repo.upsert_eval_run(run)
    null_hashes = _report_cli(generator, tmp_path / "reports")
    assert null_hashes.exit_code == 2, null_hashes.output

    del run.config_json["variant_hashes"]
    generator.repo.upsert_eval_run(run)
    omitted_hashes = _report_cli(generator, tmp_path / "reports")
    assert omitted_hashes.exit_code == 0, omitted_hashes.output


@pytest.mark.parametrize(
    ("column", "value"),
    [("estimated_cost_usd", -1.0), ("total_tokens", -7), ("runs_per_task", 0)],
)
def test_cli_rejects_invalid_run_totals(
    generator: ReportGenerator, tmp_path: Path, column: str, value: int | float
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE)
    with generator.repo.db.connect() as conn:
        conn.execute(f"UPDATE eval_runs SET {column} = ? WHERE run_id = ?", (value, run.run_id))

    result = _report_cli(generator, tmp_path / "reports")
    assert result.exit_code == 2, result.output


def test_expected_tool_error_recovery_classified_as_success(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE, ABLATION])
    # BASE: bench_failed_readiness passes with expected initial tool error and error_count == 0
    _row(
        generator,
        run,
        BASE,
        task_id="bench_failed_readiness",
        passed_one_shot=True,
        tool_calls_total=2,
        tool_calls_correct=2,
        error_count=0,
        trace_json={
            "category": "error_recovery",
            "final_output": "Recovered after readiness failure.",
            "tool_calls": [
                {"tool": "run_command", "is_error": True},
                {"tool": "run_command", "is_error": False},
            ],
            "assertion_outcomes": [{"kind": "tool_sequence", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    # ABLATION: passing assertions but unexpected tool error recorded (error_count == 1)
    _row(
        generator,
        run,
        ABLATION,
        task_id="bench_failed_readiness",
        passed_one_shot=True,
        tool_calls_total=2,
        tool_calls_correct=1,
        error_count=1,
        trace_json={
            "category": "error_recovery",
            "final_output": "Recovered after unexpected error.",
            "tool_calls": [
                {"tool": "run_command", "is_error": True},
                {"tool": "run_command", "is_error": False},
            ],
            "assertion_outcomes": [{"kind": "tool_sequence", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )

    paths = generator.generate(output_dir=tmp_path / "reports")
    bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
    base, ablation = bundle.variants[0], bundle.variants[1]

    assert base.metrics.one_shot_pass_rate == 1.0
    assert base.metrics.error_rate == 0.0
    assert base.failure_taxonomy == {}
    assert base.failure_excerpts == []
    assert len(base.success_excerpts) == 1
    assert base.success_excerpts[0].task_id == "bench_failed_readiness"
    assert base.success_excerpts[0].tool_calls_summary == {
        "run_command (error)": 1,
        "run_command": 1,
    }
    base_md = paths.variant_paths[BASE].read_text()
    assert "Recovered after readiness failure." in base_md
    assert "### 代表性失败 / Representative failure excerpts\n\nN/A" in base_md

    assert ablation.metrics.error_rate == 1.0
    assert ablation.failure_taxonomy == {"tool_error": 1}
    assert len(ablation.failure_excerpts) == 1
    assert ablation.success_excerpts == []


def test_tool_error_attribution_uses_scorer_correctness_not_raw_is_error(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE, ABLATION])
    # BASE: bench_failed_readiness tool calls are both correct (expected first error),
    # only final JSON assertion fails -> assertion_failure ONLY (no spurious tool_error).
    _row(
        generator,
        run,
        BASE,
        task_id="bench_failed_readiness",
        passed_one_shot=False,
        tool_calls_total=2,
        tool_calls_correct=2,
        error_count=1,
        trace_json={
            "category": "error_recovery",
            "final_output": "not json",
            "tool_calls": [
                {"tool": "run_command", "is_error": True},
                {"tool": "run_command", "is_error": False},
            ],
            "assertion_outcomes": [
                {"kind": "tool_sequence", "detail": "ok", "passed": True},
                {"kind": "json_output", "detail": "invalid json", "passed": False},
            ],
            "intent_score_source": "deterministic",
            "intent_score_value": 0.5,
        },
    )
    # ABLATION: tool call returned is_error=False but scorer marked it incorrect,
    # and final assertion also fails -> BOTH assertion_failure AND tool_error.
    _row(
        generator,
        run,
        ABLATION,
        task_id="bench_failed_readiness",
        passed_one_shot=False,
        tool_calls_total=1,
        tool_calls_correct=0,
        error_count=2,
        trace_json={
            "category": "error_recovery",
            "final_output": "wrong output",
            "tool_calls": [{"tool": "run_command", "is_error": False}],
            "assertion_outcomes": [
                {"kind": "json_output", "detail": "mismatch", "passed": False},
            ],
            "intent_score_source": "deterministic",
            "intent_score_value": 0.0,
        },
    )

    paths = generator.generate(output_dir=tmp_path / "reports")
    bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
    base, ablation = bundle.variants[0], bundle.variants[1]

    assert base.failure_taxonomy == {"assertion_failure": 1}
    assert base.failure_excerpts[0].failure_categories == ["assertion_failure"]
    assert base.failure_excerpts[0].tool_calls_summary == {
        "run_command (error)": 1,
        "run_command": 1,
    }

    assert ablation.failure_taxonomy == {"assertion_failure": 1, "tool_error": 1}
    assert ablation.failure_excerpts[0].failure_categories == ["assertion_failure", "tool_error"]
    assert ablation.failure_excerpts[0].tool_calls_summary == {"run_command": 1}


def test_evidence_url_suppresses_credential_query_and_retains_ref_id(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLAYBOOK_TEST_API_KEY", "fixtureEnvPathSecret")
    copy = tmp_path / "prompts"
    shutil.copytree(generator.prompts_dir, copy)
    token_link_id = "c" * 64
    frag_link_id = "d" * 64
    pass_link_id = "e" * 64
    phpsess_link_id = "f" * 64
    sessionid_link_id = "1" * 64
    encoded_ghp_link_id = "2" * 64
    matrix_jsess_link_id = "5" * 64
    nested_redir_link_id = "6" * 64
    title_echo_link_id = "7" * 64
    scheme_rel_link_id = "8" * 64
    deep_nested_link_id = "9" * 64
    spa_frag_link_id = "a" * 64
    env_path_secret_link_id = "a4" * 32
    safe_paren_unsafe_title_id = "b" * 64
    safe_paren_safe_title_id = "0" * 64
    safe_apostrophe_title_id = "a1" * 32
    safe_scheme_rel_title_id = "a2" * 32
    safe_note_unsafe_url_id = "a3" * 32
    safe_html_entity_title_id = "a5" * 32
    safe_task_routing_id = "3" * 64
    safe_disk_cache_id = "4" * 64
    manifest_path = load_all_variants(copy)[ABLATION].manifest_path
    manifest_data = yaml.safe_load(manifest_path.read_text())
    manifest_data["description"] = (
        "Compact text prompt (see https://example.org/desc?sessionid=fixtureDesc)"
    )
    manifest_data["evidence_refs"] = [
        {"source_kind": "ingested_link", "ref_id": token_link_id, "note": "Query token"},
        {"source_kind": "ingested_link", "ref_id": frag_link_id, "note": "Fragment key"},
        {"source_kind": "ingested_link", "ref_id": pass_link_id, "note": "Empty user password"},
        {"source_kind": "ingested_link", "ref_id": phpsess_link_id, "note": "PHP session ID"},
        {"source_kind": "ingested_link", "ref_id": sessionid_link_id, "note": "Session ID"},
        {"source_kind": "ingested_link", "ref_id": encoded_ghp_link_id, "note": "Encoded token"},
        {"source_kind": "ingested_link", "ref_id": matrix_jsess_link_id, "note": "Path matrix ID"},
        {"source_kind": "ingested_link", "ref_id": nested_redir_link_id, "note": "Nested redirect"},
        {"source_kind": "ingested_link", "ref_id": title_echo_link_id, "note": "Title URL echo"},
        {"source_kind": "ingested_link", "ref_id": scheme_rel_link_id, "note": "Scheme-rel redir"},
        {"source_kind": "ingested_link", "ref_id": deep_nested_link_id, "note": "4-hop redirect"},
        {"source_kind": "ingested_link", "ref_id": spa_frag_link_id, "note": "SPA fragment"},
        {
            "source_kind": "ingested_link",
            "ref_id": env_path_secret_link_id,
            "note": "Env secret in archived URL path",
        },
        {
            "source_kind": "ingested_link",
            "ref_id": safe_paren_unsafe_title_id,
            "note": "Safe URL with unsafe paren URL in title",
        },
        {
            "source_kind": "ingested_link",
            "ref_id": safe_paren_safe_title_id,
            "note": "Safe URL with safe paren URL in title",
        },
        {
            "source_kind": "ingested_link",
            "ref_id": safe_apostrophe_title_id,
            "note": "Safe URL with apostrophe URL in title",
        },
        {
            "source_kind": "ingested_link",
            "ref_id": safe_scheme_rel_title_id,
            "note": "Safe URL with scheme-relative URL in title",
        },
        {
            "source_kind": "ingested_link",
            "ref_id": safe_note_unsafe_url_id,
            "note": "Archived https://example.org/cb?sessionid=fixtureNote",
        },
        {
            "source_kind": "ingested_link",
            "ref_id": safe_html_entity_title_id,
            "note": "Safe URL with HTML-escaped query params in title",
        },
        {"source_kind": "ingested_link", "ref_id": safe_task_routing_id, "note": "Task routing"},
        {"source_kind": "ingested_link", "ref_id": safe_disk_cache_id, "note": "Disk cache"},
    ]
    manifest_path.write_text(yaml.safe_dump(manifest_data, sort_keys=False))
    patched = ReportGenerator(generator.repo, copy, generator.datasets_dir)
    run = _record(patched, [BASE, ABLATION])
    _row(patched, run, BASE, passed_one_shot=True)
    _row(patched, run, ABLATION, passed_one_shot=True)
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=token_link_id,
            original_url="https://example.com/doc?access_token=fixture-url-secret",
            resolved_url="https://example.com/doc?access_token=fixture-url-secret",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=frag_link_id,
            original_url="https://example.com/doc#api_key=fixture-frag-secret",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=pass_link_id,
            original_url="https://:fixture-pass-secret@example.com/doc",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=phpsess_link_id,
            original_url="https://example.com/doc?PHPSESSID=fakeSessionValue",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=sessionid_link_id,
            original_url="https://example.com/doc?sessionid=fakeSessionValue2",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=encoded_ghp_link_id,
            original_url="https://example.com/doc?ref=gh%70_fakePrefixValue",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=matrix_jsess_link_id,
            original_url="https://example.com/app;jsessionid=fixtureSession",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=nested_redir_link_id,
            original_url=(
                "https://example.com/login?"
                "next=https%3A%2F%2Fexample.com%2Fcb%3Fsessionid%3DfixtureNested"
            ),
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=title_echo_link_id,
            original_url="https://example.com/page?sessionid=fixtureTitle",
            title="Page https://example.com/page?sessionid=fixtureTitle",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=scheme_rel_link_id,
            original_url=(
                "https://example.org/login?next=%2F%2Fuser%3AfixtureSchemeRel%40example.org%2F"
            ),
        )
    )
    hop = "https://example.org/cb?sessionid=fixtureDeep4"
    for step in range(4):
        hop = f"https://example.org/r{step}?next={quote(hop, safe='')}"
    patched.repo.upsert_link(LinkRecord(url_hash=deep_nested_link_id, original_url=hop))
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=spa_frag_link_id,
            original_url="https://example.org/app#/callback?token=fixtureFragRoute",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=env_path_secret_link_id,
            original_url="https://example.org/docs/fixtureEnvPathSecret",
        )
    )
    safe_paren_article = "https://example.org/docs/paren-article"
    safe_paren_preserved = "https://example.org/docs/paren-safe"
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=safe_paren_unsafe_title_id,
            original_url=safe_paren_article,
            title="Ref https://example.org/wiki/A_(B)?sessionid=fixtureParen",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=safe_paren_safe_title_id,
            original_url=safe_paren_preserved,
            title="See [wiki](https://example.org/wiki/A_(B)).",
        )
    )
    safe_apostrophe_article = "https://example.org/docs/apostrophe-article"
    safe_scheme_rel_article = "https://example.org/docs/scheme-rel-article"
    safe_note_article = "https://example.org/docs/note-article"
    safe_html_entity_article = "https://example.org/docs/html-entity-article"
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=safe_apostrophe_title_id,
            original_url=safe_apostrophe_article,
            title=(
                "Bio https://example.org/wiki/O'Brien?sessionid=fixtureApostrophe "
                "and 'https://example.org/wiki/O'Brien'"
            ),
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=safe_scheme_rel_title_id,
            original_url=safe_scheme_rel_article,
            title=(
                "[docs](//example.org/cb?sessionid=fixtureRelative) "
                "and [safe](//example.org/docs/guide)"
            ),
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=safe_note_unsafe_url_id,
            original_url=safe_note_article,
            title="Safe archived article",
        )
    )
    patched.repo.upsert_link(
        LinkRecord(
            url_hash=safe_html_entity_title_id,
            original_url=safe_html_entity_article,
            title=(
                "[docs](//example.org/share?item=1&amp;sig=fixtureSignature) "
                "and [ok](//example.org/share?item=1&amp;page=2)"
            ),
        )
    )
    safe_routing_url = "https://example.com/docs/task-routing"
    safe_cache_url = "https://example.com/docs/disk-cache"
    patched.repo.upsert_link(
        LinkRecord(url_hash=safe_task_routing_id, original_url=safe_routing_url)
    )
    patched.repo.upsert_link(LinkRecord(url_hash=safe_disk_cache_id, original_url=safe_cache_url))

    paths = patched.generate(output_dir=tmp_path / "reports")
    raw = paths.metrics_json_path.read_text()
    markdown = paths.variant_paths[ABLATION].read_text()
    bundle = RunReportBundle.model_validate_json(raw)
    assert bundle.variants[1].description == "Compact text prompt (see [redacted])"
    refs = bundle.variants[1].evidence_refs
    assert [ref.ref_id for ref in refs] == [
        token_link_id,
        frag_link_id,
        pass_link_id,
        phpsess_link_id,
        sessionid_link_id,
        encoded_ghp_link_id,
        matrix_jsess_link_id,
        nested_redir_link_id,
        title_echo_link_id,
        scheme_rel_link_id,
        deep_nested_link_id,
        spa_frag_link_id,
        env_path_secret_link_id,
        safe_paren_unsafe_title_id,
        safe_paren_safe_title_id,
        safe_apostrophe_title_id,
        safe_scheme_rel_title_id,
        safe_note_unsafe_url_id,
        safe_html_entity_title_id,
        safe_task_routing_id,
        safe_disk_cache_id,
    ]
    assert all(ref.url is None for ref in refs[:13])
    assert refs[8].title == "Page [redacted]"
    assert refs[13].url == safe_paren_article
    assert refs[13].title == "Ref [redacted]"
    assert refs[14].url == safe_paren_preserved
    assert refs[14].title == "See [wiki](https://example.org/wiki/A_(B))."
    assert refs[15].url == safe_apostrophe_article
    assert refs[15].title == "Bio [redacted] and 'https://example.org/wiki/O'Brien'"
    assert refs[16].url == safe_scheme_rel_article
    assert refs[16].title == "[docs]([redacted]) and [safe](//example.org/docs/guide)"
    assert refs[17].url == safe_note_article
    assert refs[17].note == "Archived [redacted]"
    assert refs[18].url == safe_html_entity_article
    assert refs[18].title == "[docs]([redacted]) and [ok](//example.org/share?item=1&amp;page=2)"
    assert refs[19].url == safe_routing_url
    assert refs[20].url == safe_cache_url
    for secret in (
        "fixture-url-secret",
        "fixture-frag-secret",
        "fixture-pass-secret",
        "fakeSessionValue",
        "fakeSessionValue2",
        "fakePrefixValue",
        "fixtureSession",
        "fixtureNested",
        "fixtureTitle",
        "fixtureSchemeRel",
        "fixtureDeep4",
        "fixtureFragRoute",
        "fixtureEnvPathSecret",
        "fixtureParen",
        "fixtureApostrophe",
        "fixtureRelative",
        "fixtureNote",
        "fixtureDesc",
        "fixtureSignature",
    ):
        assert secret not in raw
        assert secret not in markdown
    assert token_link_id in markdown
    assert matrix_jsess_link_id in markdown and nested_redir_link_id in markdown
    assert scheme_rel_link_id in markdown and deep_nested_link_id in markdown
    assert env_path_secret_link_id in markdown
    assert safe_paren_article in markdown and "Ref \\[redacted\\]" in markdown
    assert "https://example.org/wiki/A\\_(B)" in markdown
    assert "https://example.org/wiki/O'Brien" in markdown
    assert "//example.org/docs/guide" in markdown
    assert "//example.org/share?item=1&amp;amp;page=2" in markdown
    assert "Archived \\[redacted\\]" in markdown
    assert safe_routing_url in markdown and safe_cache_url in markdown


def test_summary_includes_reusable_playbook_template_when_hash_matches(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    monkeypatch.setenv("PLAYBOOK_MAX_RUN_TOKENS", "1")
    run = _record(generator, [BASE, ABLATION])
    _row(generator, run, BASE, passed_one_shot=True, input_tokens=200, output_tokens=50)
    _row(generator, run, ABLATION, passed_one_shot=True, input_tokens=100, output_tokens=30)

    paths = generator.generate(output_dir=tmp_path / "reports")
    bundle = RunReportBundle.model_validate_json(paths.metrics_json_path.read_text())
    summary = paths.summary_path.read_text()
    playbook = bundle.recommended_playbook
    assert playbook is not None
    assert playbook.scenario == "balanced"
    assert playbook.variant_id == ABLATION
    assert playbook.manifest_hash_matches is True
    assert playbook.manifest_path == f"prompts/optimized/{ABLATION}.yaml"
    assert playbook.template_path is not None and playbook.template_path.startswith("prompts/")
    assert playbook.rendered_prompt is not None and len(playbook.rendered_prompt) > 20
    assert "## 可复用提示词模板 / Reusable Prompt Playbook template" in summary
    assert f"variants/{ABLATION}.md" in summary
    assert playbook.rendered_prompt.splitlines()[0] in summary

    # When local prompt hash drifts, template body is omitted to prevent version drift.
    drifted_prompts = tmp_path / "drifted_prompts"
    shutil.copytree(generator.prompts_dir, drifted_prompts)
    ablation_variant = load_all_variants(drifted_prompts)[ABLATION]
    tpl_file = ablation_variant.manifest_path.parent / ablation_variant.manifest.template_file
    tpl_file.write_text(tpl_file.read_text() + "\nDRIFTED LINE\n")
    drifted_gen = ReportGenerator(generator.repo, drifted_prompts, generator.datasets_dir)
    drifted_paths = drifted_gen.generate(output_dir=tmp_path / "drifted_reports")
    drifted_bundle = RunReportBundle.model_validate_json(
        drifted_paths.metrics_json_path.read_text()
    )
    assert drifted_bundle.recommended_playbook is not None
    assert drifted_bundle.recommended_playbook.manifest_hash_matches is False
    assert drifted_bundle.recommended_playbook.rendered_prompt is None
    assert "DRIFTED LINE" not in drifted_paths.summary_path.read_text()

    # Custom prompt directory reports the actual loaded path, never a fabricated prompts/ path.
    custom_prompts = tmp_path / "historical-fixtures" / "prompts-v1"
    shutil.copytree(generator.prompts_dir, custom_prompts)
    custom_base = load_all_variants(custom_prompts)[BASE]
    custom_tpl = custom_base.manifest_path.parent / custom_base.manifest.template_file
    custom_tpl.write_text(custom_tpl.read_text() + "\nHISTORICAL V1\n")
    custom_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "custom.db")),
        custom_prompts,
        generator.datasets_dir,
    )
    custom_gen.repo.db.migrate()
    custom_run = _record(custom_gen, [BASE])
    _row(custom_gen, custom_run, BASE, passed_one_shot=True)
    custom_paths = custom_gen.generate(output_dir=tmp_path / "custom_reports")
    custom_bundle = RunReportBundle.model_validate_json(custom_paths.metrics_json_path.read_text())
    assert custom_bundle.recommended_playbook is not None
    assert custom_bundle.recommended_playbook.manifest_hash_matches is True
    assert custom_bundle.recommended_playbook.manifest_path is not None
    assert custom_bundle.recommended_playbook.manifest_path == f"prompts-v1/baseline/{BASE}.yaml"
    assert custom_bundle.recommended_playbook.manifest_path != f"prompts/baseline/{BASE}.yaml"
    assert "HISTORICAL V1" in custom_paths.summary_path.read_text()

    # Hash-matched template or static prefix with credential-like content omits body safely.
    for target_kind, variant_name, secret_line in (
        (
            "template",
            ABLATION,
            "Example link: https://example.org/cb?sessionid=fixturePromptSession",
        ),
        (
            "prefix",
            "opt_cache_layered_v1",
            "Prefix link: https://example.org/cb?sessionid=fixturePrefixSession",
        ),
    ):
        secret_prompts = tmp_path / f"secret_{target_kind}_prompts"
        shutil.copytree(generator.prompts_dir, secret_prompts)
        loaded_variant = load_all_variants(secret_prompts)[variant_name]
        if target_kind == "template":
            target_file = (
                loaded_variant.manifest_path.parent / loaded_variant.manifest.template_file
            )
        else:
            assert loaded_variant.manifest.static_prefix_file is not None
            target_file = (
                loaded_variant.manifest_path.parent / loaded_variant.manifest.static_prefix_file
            )
        target_file.write_text(target_file.read_text() + f"\n{secret_line}\n")
        secret_gen = ReportGenerator(
            PlaybookRepository(Database(tmp_path / f"secret_{target_kind}.db")),
            secret_prompts,
            generator.datasets_dir,
        )
        secret_gen.repo.db.migrate()
        secret_run = _record(secret_gen, [variant_name])
        _row(secret_gen, secret_run, variant_name, passed_one_shot=True)
        secret_paths = secret_gen.generate(output_dir=tmp_path / f"secret_{target_kind}_reports")
        secret_raw = secret_paths.metrics_json_path.read_text()
        secret_summary = secret_paths.summary_path.read_text()
        secret_bundle = RunReportBundle.model_validate_json(secret_raw)
        rec = secret_bundle.recommended_playbook
        assert rec is not None
        assert rec.variant_id == variant_name
        assert rec.manifest_hash_matches is True
        assert rec.manifest_path is not None and rec.template_path is not None
        if target_kind == "prefix":
            assert rec.static_prefix_path is not None
            assert rec.static_prefix_path.replace("_", "\\_") in secret_summary
        assert rec.rendered_prompt is None
        assert rec.omission_reason is not None and "credential-like" in rec.omission_reason
        assert rec.variant_sha256 in secret_summary
        assert rec.manifest_path.replace("_", "\\_") in secret_summary
        assert "credential-like" in secret_summary
        assert "fixturePromptSession" not in secret_raw
        assert "fixturePromptSession" not in secret_summary
        assert "fixturePrefixSession" not in secret_raw
        assert "fixturePrefixSession" not in secret_summary


def test_encoded_env_secret_and_relative_links_consistent_across_report_surfaces(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLAYBOOK_TEST_API_KEY", "fixture-env-secret")
    monkeypatch.setenv("DB_PWD", "fixtureDbPwdOnly")
    monkeypatch.setenv("PWD", "/safe/workspace/cwd-value")
    encoded_secret_url = "https://example.org/docs/fixture%2Denv%2Dsecret"
    mixed_secret_url = "https://example.org/docs/fixture&#37;2Denv&#37;2Dsecret"
    mixed_plain_token = "fixture&#37;2Denv&#37;2Dsecret"
    utf8_basic_token = base64.b64encode("用户:密码fixture".encode()).decode()
    nbsp_basic_token = base64.b64encode("user:pass\u00a0fixtureNbsp".encode()).decode()
    prompts_dir = tmp_path / "prompts"
    shutil.copytree(generator.prompts_dir, prompts_dir)
    ablation = load_all_variants(prompts_dir)[ABLATION]
    manifest_data = yaml.safe_load(ablation.manifest_path.read_text())
    src_link_id = "c1" * 32
    title_link_id = "c2" * 32
    rel_link_id = "c3" * 32
    mixed_src_link_id = "c4" * 32
    mixed_title_link_id = "c5" * 32
    mixed_plain_title_id = "c6" * 32
    manifest_data["evidence_refs"] = [
        {"source_kind": "ingested_link", "ref_id": src_link_id, "note": "Encoded env URL source"},
        {"source_kind": "ingested_link", "ref_id": title_link_id, "note": "Encoded env URL title"},
        {"source_kind": "ingested_link", "ref_id": rel_link_id, "note": "Relative link title"},
        {"source_kind": "ingested_link", "ref_id": mixed_src_link_id, "note": "Mixed enc source"},
        {"source_kind": "ingested_link", "ref_id": mixed_title_link_id, "note": "Mixed enc title"},
        {
            "source_kind": "ingested_link",
            "ref_id": mixed_plain_title_id,
            "note": "Mixed plain title",
        },
    ]
    ablation.manifest_path.write_text(yaml.safe_dump(manifest_data, sort_keys=False))
    tpl_file = ablation.manifest_path.parent / ablation.manifest.template_file
    tpl_file.write_text(tpl_file.read_text() + f"\nReference: {encoded_secret_url}\n")

    gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "encoded.db")),
        prompts_dir,
        generator.datasets_dir,
    )
    gen.repo.db.migrate()
    gen.repo.upsert_link(LinkRecord(url_hash=src_link_id, original_url=encoded_secret_url))
    gen.repo.upsert_link(
        LinkRecord(
            url_hash=title_link_id,
            original_url="https://example.org/docs/safe-title-host",
            title=f"See {encoded_secret_url}",
        )
    )
    gen.repo.upsert_link(
        LinkRecord(
            url_hash=rel_link_id,
            original_url="https://example.org/docs/safe-relative-host",
            title=(
                "[Download](/share?item=1&sig=fixtureSignedDownload) "
                "and [Guide](/docs/guide) and [Wiki](/wiki/A_(B))"
            ),
        )
    )
    gen.repo.upsert_link(LinkRecord(url_hash=mixed_src_link_id, original_url=mixed_secret_url))
    gen.repo.upsert_link(
        LinkRecord(
            url_hash=mixed_title_link_id,
            original_url="https://example.org/docs/safe-mixed-host",
            title=f"Mixed {mixed_secret_url}",
        )
    )
    gen.repo.upsert_link(
        LinkRecord(
            url_hash=mixed_plain_title_id,
            original_url="https://example.org/docs/safe-plain-host",
            title=f"Plaintext {mixed_plain_token} title",
        )
    )
    run = _record(gen, [ABLATION])
    _row(
        gen,
        run,
        ABLATION,
        task_id="task-auth-and-links",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                f"Send Bearer fixtureTicket, Bearer ~fixtureStartTilde, Bearer fixture~MidTilde, "
                f"Basic {utf8_basic_token}, or Basic {nbsp_basic_token}.\n"
                "> [dl]: /share?item=1&sig=fixtureBlockquoteSig\n"
                "> [safe-bq]: /docs/safe-blockquote\n"
                "[dl2]: /share?item=1&sig=fixtureRefTrace\n"
                "[nl](\n/share?item=1&sig=fixtureNlTrace\n)\n"
                "[safe-ref]: /docs/safe-ref\n"
            ),
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    _row(
        gen,
        run,
        ABLATION,
        task_id="task-mixed-plain-output",
        passed_one_shot=True,
        trace_json={
            "category": "Bearer fixtureCategoryTicket",
            "final_output": f"Echoed {mixed_plain_token} outside URL.",
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    paths = gen.generate(output_dir=tmp_path / "encoded_reports")
    raw = paths.metrics_json_path.read_text()
    summary = paths.summary_path.read_text()
    variant_md = paths.variant_paths[ABLATION].read_text()
    bundle = RunReportBundle.model_validate_json(raw)

    assert set(bundle.variants[0].metrics.by_category) == {"code_edit", "unknown"}
    refs = bundle.variants[0].evidence_refs
    assert refs[0].ref_id == src_link_id and refs[0].url is None
    assert refs[1].url == "https://example.org/docs/safe-title-host"
    assert refs[1].title == "See [redacted]"
    assert refs[2].url == "https://example.org/docs/safe-relative-host"
    assert (
        refs[2].title == "[Download]([redacted]) and [Guide](/docs/guide) and [Wiki](/wiki/A_(B))"
    )
    assert refs[3].ref_id == mixed_src_link_id and refs[3].url is None
    assert refs[4].url == "https://example.org/docs/safe-mixed-host"
    assert refs[4].title == "Mixed [redacted]"
    assert refs[5].url == "https://example.org/docs/safe-plain-host"
    assert refs[5].title == "[redacted: excerpt omitted due to sanitization limit]"
    assert bundle.recommended_playbook is not None
    assert bundle.recommended_playbook.manifest_hash_matches is True
    assert bundle.recommended_playbook.rendered_prompt is None
    for secret in (
        "fixture%2Denv%2Dsecret",
        "fixture&#37;2Denv&#37;2Dsecret",
        "fixture-env-secret",
        "fixtureSignedDownload",
        "fixtureTicket",
        "fixtureStartTilde",
        "fixture~MidTilde",
        utf8_basic_token,
        nbsp_basic_token,
        "fixtureBlockquoteSig",
        "fixtureRefTrace",
        "fixtureNlTrace",
        "fixtureCategoryTicket",
    ):
        assert secret not in raw
        assert secret not in summary
        assert secret not in variant_md
    assert "/docs/guide" in variant_md
    assert "/docs/safe-ref" in variant_md
    assert "/docs/safe-blockquote" in variant_md

    # Verify links, mixed encoding, UTF-8/NBSP Basic, and tilde Bearer handling in templates.
    for case, extra_line, should_publish, leaked_token in (
        (
            "mixed_encoded_env_url",
            f"Reference: {mixed_secret_url}",
            False,
            "fixture&#37;2Denv&#37;2Dsecret",
        ),
        (
            "unsafe_relative",
            "Fetch [Download](/share?item=1&sig=fixtureSignedDownload) first.",
            False,
            "fixtureSignedDownload",
        ),
        (
            "unsafe_ref_definition",
            "See [Download][dl].\n\n[dl]: /share?item=1&sig=fixtureRefSig",
            False,
            "fixtureRefSig",
        ),
        (
            "unsafe_blockquote_ref",
            "> See [Download][dl].\n>\n> [dl]: /share?item=1&sig=fixtureBqRefSig",
            False,
            "fixtureBqRefSig",
        ),
        (
            "unsafe_newline_inline",
            "Fetch [Download](\n/share?item=1&sig=fixtureNewlineSig\n) first.",
            False,
            "fixtureNewlineSig",
        ),
        (
            "safe_prose_and_relative",
            (
                "Follow basic instructions. See [Guide](\n/docs/guide\n), [Overview](#overview), "
                "and [Docs][safe-doc].\n\n[safe-doc]: /docs/reference\n"
                "> [safe-bq]: /docs/blockquote-guide"
            ),
            True,
            None,
        ),
        (
            "real_basic_b64",
            "Send Basic dXNlcjpmaXh0dXJlQmFzaWM= to authenticate.",
            False,
            "dXNlcjpmaXh0dXJlQmFzaWM=",
        ),
        (
            "utf8_basic_b64",
            f"Send Basic {utf8_basic_token} to authenticate.",
            False,
            utf8_basic_token,
        ),
        (
            "nbsp_basic_b64",
            f"Send Basic {nbsp_basic_token} to authenticate.",
            False,
            nbsp_basic_token,
        ),
        (
            "standalone_bearer_ticket",
            "Send Bearer fixtureTicket to authenticate.",
            False,
            "fixtureTicket",
        ),
        (
            "bearer_leading_tilde",
            "Send Bearer ~fixtureStartTilde to authenticate.",
            False,
            "fixtureStartTilde",
        ),
        (
            "bearer_mid_tilde",
            "Send Bearer fixture~MidTilde to authenticate.",
            False,
            "fixture~MidTilde",
        ),
        (
            "auth_basic_header",
            "Header Authorization: Basic fixtureHeaderBasic must not leak.",
            False,
            "fixtureHeaderBasic",
        ),
    ):
        case_prompts = tmp_path / f"prompts_{case}"
        shutil.copytree(generator.prompts_dir, case_prompts)
        case_variant = load_all_variants(case_prompts)[ABLATION]
        case_tpl = case_variant.manifest_path.parent / case_variant.manifest.template_file
        case_tpl.write_text(case_tpl.read_text() + f"\n{extra_line}\n")
        case_gen = ReportGenerator(
            PlaybookRepository(Database(tmp_path / f"{case}.db")),
            case_prompts,
            generator.datasets_dir,
        )
        case_gen.repo.db.migrate()
        case_run = _record(case_gen, [ABLATION])
        _row(case_gen, case_run, ABLATION, passed_one_shot=True)
        case_paths = case_gen.generate(output_dir=tmp_path / f"reports_{case}")
        case_raw = case_paths.metrics_json_path.read_text()
        case_summary = case_paths.summary_path.read_text()
        case_bundle = RunReportBundle.model_validate_json(case_raw)
        rec = case_bundle.recommended_playbook
        assert rec is not None and rec.manifest_hash_matches is True
        if should_publish:
            assert rec.rendered_prompt is not None
            assert "Follow basic instructions." in rec.rendered_prompt
            assert "[Guide](\n/docs/guide\n)" in rec.rendered_prompt
            assert "[safe-doc]: /docs/reference" in rec.rendered_prompt
            assert "Follow basic instructions." in case_summary
        else:
            assert rec.rendered_prompt is None
            assert rec.omission_reason is not None
            assert leaked_token is not None
            assert leaked_token not in case_raw
            assert leaked_token not in case_summary


def test_report_cli_uses_playbook_reports_dir_when_output_omitted(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _record(generator, [BASE])
    _row(generator, run, BASE, passed_one_shot=True)
    configured_dir = tmp_path / "env_reports"
    cwd_dir = tmp_path / "workdir"
    cwd_dir.mkdir()
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setenv("PLAYBOOK_REPORTS_DIR", str(configured_dir))

    result = CliRunner().invoke(
        app,
        [
            "report",
            "--run-id",
            run.run_id,
            "--db-path",
            str(generator.repo.db.db_path),
            "--prompts-dir",
            str(generator.prompts_dir),
            "--datasets-dir",
            str(generator.datasets_dir),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (configured_dir / run.run_id / "summary.md").is_file()
    assert (configured_dir / run.run_id / "metrics.json").is_file()
    assert not (cwd_dir / "reports").exists()

    explicit_dir = tmp_path / "cli_override_reports"
    override = CliRunner().invoke(
        app,
        [
            "report",
            "--run-id",
            run.run_id,
            "--output",
            str(explicit_dir),
            "--db-path",
            str(generator.repo.db.db_path),
            "--prompts-dir",
            str(generator.prompts_dir),
            "--datasets-dir",
            str(generator.datasets_dir),
        ],
    )
    assert override.exit_code == 0, override.output
    assert (explicit_dir / run.run_id / "summary.md").is_file()


def test_metadata_sanitization_control_char_split_zwj_basic_and_linear_list_scan(
    generator: ReportGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLAYBOOK_TEST_API_KEY", "fixture-env-secret")
    monkeypatch.setenv("DB_PWD", "fixtureDbPwdOnly")
    monkeypatch.setenv("PWD", "/safe/workspace/cwd-value")
    zwj_basic_token = base64.b64encode("user:pass\u200dfixtureZwj".encode()).decode()
    ctrl_basic_token = base64.b64encode(b"user:pass\x00ctrl").decode()
    split_secret = "fixture-env-\x07secret"
    prompts_dir = tmp_path / "prompts"
    shutil.copytree(generator.prompts_dir, prompts_dir)
    ablation = load_all_variants(prompts_dir)[ABLATION]
    manifest_data = yaml.safe_load(ablation.manifest_path.read_text())
    split_title_id = "d1" * 32
    manifest_data["evidence_refs"] = [
        {"source_kind": "ingested_link", "ref_id": split_title_id, "note": "Control-split title"},
    ]
    ablation.manifest_path.write_text(yaml.safe_dump(manifest_data, sort_keys=False))
    tpl_file = ablation.manifest_path.parent / ablation.manifest.template_file
    tpl_file.write_text(
        tpl_file.read_text() + f"\nFollow basic instructions. Example Basic {ctrl_basic_token}.\n"
    )

    gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review28.db")),
        prompts_dir,
        generator.datasets_dir,
    )
    gen.repo.db.migrate()
    gen.repo.upsert_link(
        LinkRecord(
            url_hash=split_title_id,
            original_url="https://example.org/docs/safe-split-host",
            title=f"Title {split_secret} end",
        )
    )
    run = _record(gen, [ABLATION])
    run.model = "mock-fixture-env-secret"
    run.suite_name = "suite-fixture-env-secret"
    run.config_json["judge_model"] = "judge-fixture-env-secret"
    run.config_json["effective_prices"] = {run.model: [0.001, 0.0005, 0.002]}
    gen.repo.upsert_eval_run(run)
    with gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE eval_runs SET model = ?, suite_name = ? WHERE run_id = ?",
            (run.model, run.suite_name, run.run_id),
        )
    _row(
        gen,
        run,
        ABLATION,
        task_id="task-split-and-zwj",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                f"Split {split_secret} and Basic {zwj_basic_token}.\n"
                "Isolated DB env value: fixtureDbPwdOnly; cwd=/safe/workspace/cwd-value\n"
                "[three\nline\nlabel]: /share?item=1&sig=fixtureThreeLineSig\n"
                "[safe\nthree\nline]: /docs/three-line-safe\n"
                "[esc \\[open\nmid \\]close\nend]: /share?item=1&sig=fixtureEscapedBracketSig\n"
                "[safe \\[open\nmid \\]close\nend]: /docs/escaped-bracket-safe\n"
            ),
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    _row(
        gen,
        run,
        ABLATION,
        task_id="task-odbc-and-webhook",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "Driver={ODBC Driver 18};Server=db.example;UID=sa;PWD=fixtureOdbcPwd;Encrypt=yes\n"
                "Driver={ODBC Driver 18};PWD={odbcLineOne}}escaped\nodbcLineTwo};Encrypt=yes\n"
                "PASSWD=fixturePasswdVal\n"
                "Discord: https://discord.com/api/v10/webhooks/123/fixtureDiscordV10\n"
                "Tg: https://api.telegram.org/file/bot123:fixtureTgFile/a.jpg\n"
            ),
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    _row(
        gen,
        run,
        ABLATION,
        task_id="task-slack-webhooks",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "Slack: https://hooks.slack.com/services/T0/B0/fixtureSlackHook, "
                "hooks.slack.com/services/T0/B0/fixtureNoSchemeSlack, "
                "hooks.slack.com:443/services/T0/B0/FixturePortHook, "
                "hooks.slack.com.:443/services/T0/B0/FixtureDotPortHook\n"
                "Comma: https://hooks.slack.com/docs/webhooks,"
                "hooks.slack.com/services/T0/B0/FixtureCommaHook\n"
                "Plain: hooks.slack.com/docs/webhooks,"
                "hooks.slack.com/services/T0/B0/FixtureCommaHook2\n"
                "|hooks.slack.com/docs/webhooks|hooks.slack.com/services/T0/B0/FixturePipeHook|\n"
                "Webhook:hooks.slack.com/services/T0/B0/FixtureLabelHook\n"
                "DotSeg: https://hooks.slack.com/./services/T0/B0/FixtureDotSegHook\n"
            ),
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )

    paths = gen.generate(output_dir=tmp_path / "review28_reports")
    raw = paths.metrics_json_path.read_text()
    summary = paths.summary_path.read_text()
    variant_md = paths.variant_paths[ABLATION].read_text()
    bundle = RunReportBundle.model_validate_json(raw)

    assert bundle.model == "mock-[redacted]"
    assert bundle.judge_model == "judge-[redacted]"
    assert bundle.suite_name == "suite-[redacted]"
    assert any("suite-[redacted]" in warning for warning in bundle.warnings)
    assert bundle.variants[0].evidence_refs[0].title == "Title [redacted] end"
    assert bundle.recommended_playbook is not None
    assert bundle.recommended_playbook.rendered_prompt is not None
    assert "Follow basic instructions." in bundle.recommended_playbook.rendered_prompt
    for secret in (
        "fixture-env-secret",
        zwj_basic_token,
        "fixtureOdbcPwd",
        "odbcLineOne",
        "odbcLineTwo",
        "fixturePasswdVal",
        "fixtureSlackHook",
        "fixtureNoSchemeSlack",
        "FixturePortHook",
        "FixtureDotPortHook",
        "FixtureCommaHook",
        "FixtureCommaHook2",
        "FixturePipeHook",
        "FixtureLabelHook",
        "FixtureDotSegHook",
        "fixtureDiscordV10",
        "fixtureTgFile",
        "fixtureDbPwdOnly",
        "fixtureThreeLineSig",
        "fixtureEscapedBracketSig",
    ):
        assert secret not in raw
        assert secret not in summary
        assert secret not in variant_md
    assert "/safe/workspace/cwd-value" in variant_md
    assert "https://hooks.slack.com/docs/webhooks" in variant_md
    assert "/docs/three-line-safe" in variant_md
    assert "/docs/escaped-bracket-safe" in variant_md

    # Verify escaped \[ and \] in multiline reference labels reach URL policy & templates.
    probed: list[str] = []

    def _record_probe(url: str) -> bool:
        probed.append(url)
        return True

    three_line_safe = "[line one\nline two\nline three]: /docs/three-line-policy"
    escaped_safe = "[line \\[one\nline \\]two\nline three]: /docs/escaped-policy"
    assert redact_unsafe_urls_in_text(three_line_safe, is_safe_url=_record_probe) == three_line_safe
    assert redact_unsafe_urls_in_text(escaped_safe, is_safe_url=_record_probe) == escaped_safe
    assert probed == [
        "https://relative.invalid/docs/three-line-policy",
        "https://relative.invalid/docs/escaped-policy",
    ]

    for case, extra_block, should_publish, leaked in (
        (
            "escaped_signed_ref",
            "[line \\[one\nline \\]two\nline three]: /share?item=1&sig=fixtureEscapedTplSig",
            False,
            "fixtureEscapedTplSig",
        ),
        (
            "escaped_safe_ref",
            "[line \\[one\nline \\]two\nline three]: /docs/escaped-tpl-safe",
            True,
            None,
        ),
    ):
        esc_prompts = tmp_path / f"prompts_{case}"
        shutil.copytree(generator.prompts_dir, esc_prompts)
        esc_variant = load_all_variants(esc_prompts)[ABLATION]
        esc_tpl = esc_variant.manifest_path.parent / esc_variant.manifest.template_file
        esc_tpl.write_text(esc_tpl.read_text() + f"\n{extra_block}\n")
        esc_gen = ReportGenerator(
            PlaybookRepository(Database(tmp_path / f"{case}.db")),
            esc_prompts,
            generator.datasets_dir,
        )
        esc_gen.repo.db.migrate()
        esc_run = _record(esc_gen, [ABLATION])
        _row(esc_gen, esc_run, ABLATION, passed_one_shot=True)
        esc_paths = esc_gen.generate(output_dir=tmp_path / f"reports_{case}")
        esc_raw = esc_paths.metrics_json_path.read_text()
        esc_summary = esc_paths.summary_path.read_text()
        esc_bundle = RunReportBundle.model_validate_json(esc_raw)
        assert esc_bundle.recommended_playbook is not None
        if should_publish:
            assert esc_bundle.recommended_playbook.rendered_prompt is not None
            assert "/docs/escaped-tpl-safe" in esc_bundle.recommended_playbook.rendered_prompt
        else:
            assert esc_bundle.recommended_playbook.rendered_prompt is None
            assert leaked is not None
            assert leaked not in esc_raw
            assert leaked not in esc_summary

    # Invalid suite_sha256 and metrics_schema_version must be rejected without echoing the value.
    for bad_field, bad_value in (
        ("suite_sha256", "not-a-sha-fixture-env-secret"),
        ("suite_sha256", 42),
        ("suite_sha256", None),
        ("metrics_schema_version", "bad-fixture-env-secret"),
        ("metrics_schema_version", "1.2"),
        ("metrics_schema_version", "01.2.3"),
        ("variant_sha256", "not-a-sha-fixture-env-secret"),
        ("variant_hashes", "baseline_fixture-env-secret_v1"),
    ):
        bad_gen = ReportGenerator(
            PlaybookRepository(Database(tmp_path / f"bad_{bad_field}_{bad_value}.db")),
            generator.prompts_dir,
            generator.datasets_dir,
        )
        bad_gen.repo.db.migrate()
        bad_run = _record(bad_gen, [BASE])
        _row(bad_gen, bad_run, BASE, passed_one_shot=True)
        if bad_field == "suite_sha256":
            bad_run.config_json["suite_sha256"] = bad_value
            bad_gen.repo.upsert_eval_run(bad_run)
        elif bad_field == "metrics_schema_version":
            with bad_gen.repo.db.connect() as conn:
                conn.execute(
                    "UPDATE eval_runs SET metrics_schema_version = ? WHERE run_id = ?",
                    (bad_value, bad_run.run_id),
                )
        elif bad_field == "variant_sha256":
            with bad_gen.repo.db.connect() as conn:
                conn.execute(
                    "UPDATE task_results SET variant_sha256 = ? WHERE run_id = ?",
                    (bad_value, bad_run.run_id),
                )
        else:
            bad_run.config_json["variant_hashes"][str(bad_value)] = "b" * 64
            bad_gen.repo.upsert_eval_run(bad_run)
        cli_res = _report_cli(bad_gen, tmp_path / f"reports_bad_{bad_field}_{bad_value}")
        assert cli_res.exit_code == 2
        assert bad_field in cli_res.stderr
        assert bad_run.run_id not in cli_res.stderr
        assert BASE not in cli_res.stderr
        assert "fixture-env-secret" not in cli_res.stderr

    # Path-separator + credential in persisted variant_id must never echo raw ID on stderr.
    unsafe_vid_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "unsafe_vid.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    unsafe_vid_gen.repo.db.migrate()
    unsafe_vid_run = _record(unsafe_vid_gen, [BASE])
    _row(unsafe_vid_gen, unsafe_vid_run, BASE, passed_one_shot=True)
    with unsafe_vid_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE task_results SET variant_id = ? WHERE run_id = ?",
            ("../fixture-env-secret", unsafe_vid_run.run_id),
        )
    unsafe_vid_res = _report_cli(unsafe_vid_gen, tmp_path / "reports_unsafe_vid")
    assert unsafe_vid_res.exit_code == 2
    assert "Unsafe variant ID." in unsafe_vid_res.stderr
    assert "fixture-env-secret" not in unsafe_vid_res.stderr

    # Negative turns and conflicting metadata must sanitize task_id on stderr.
    bad_turns_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "bad_turns_tid.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    bad_turns_gen.repo.db.migrate()
    bad_turns_run = _record(bad_turns_gen, [BASE])
    _row(
        bad_turns_gen,
        bad_turns_run,
        BASE,
        task_id="task-fixture-env-secret",
        trial_index=3,
        turns=-1,
    )
    bad_turns_res = _report_cli(bad_turns_gen, tmp_path / "reports_bad_turns_tid")
    assert bad_turns_res.exit_code == 2
    assert "turns" in bad_turns_res.stderr
    assert "trial 3" in bad_turns_res.stderr
    assert "fixture-env-secret" not in bad_turns_res.stderr

    conflict_tid_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "conflict_tid.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    conflict_tid_gen.repo.db.migrate()
    conflict_tid_run = _record(conflict_tid_gen, [BASE])
    _row(
        conflict_tid_gen,
        conflict_tid_run,
        BASE,
        task_id="task-fixture-env-secret",
        trial_index=0,
        trace_json={"category": "code_edit"},
    )
    _row(
        conflict_tid_gen,
        conflict_tid_run,
        BASE,
        task_id="task-fixture-env-secret",
        trial_index=1,
        trace_json={"category": "long_context"},
    )
    conflict_tid_res = _report_cli(conflict_tid_gen, tmp_path / "reports_conflict_tid")
    assert conflict_tid_res.exit_code == 2
    assert "Conflicting historical category metadata" in conflict_tid_res.stderr
    assert "fixture-env-secret" not in conflict_tid_res.stderr

    # Malformed trace_json / config_json decoders must sanitize IDs and validate int trial_index.
    corrupt_trace_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "corrupt_trace_secret.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    corrupt_trace_gen.repo.db.migrate()
    corrupt_trace_run = _record(corrupt_trace_gen, [BASE])
    _row(
        corrupt_trace_gen,
        corrupt_trace_run,
        BASE,
        task_id="task-fixture-env-secret",
        trial_index=5,
    )
    with corrupt_trace_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE task_results SET trace_json = '{', trial_index = ? WHERE run_id = ?",
            ("trial-fixture-env-secret", corrupt_trace_run.run_id),
        )
    corrupt_trace_res = _report_cli(corrupt_trace_gen, tmp_path / "reports_corrupt_trace_secret")
    assert corrupt_trace_res.exit_code == 2
    assert "fixture-env-secret" not in corrupt_trace_res.stderr

    corrupt_cfg_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "corrupt_cfg_secret.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    corrupt_cfg_gen.repo.db.migrate()
    corrupt_cfg_run = _record(corrupt_cfg_gen, [BASE])
    with corrupt_cfg_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE eval_runs SET run_id = ?, config_json = '{' WHERE run_id = ?",
            ("run-fixture-env-secret", corrupt_cfg_run.run_id),
        )
    corrupt_cfg_res = _report_cli(corrupt_cfg_gen, tmp_path / "reports_corrupt_cfg_secret")
    assert corrupt_cfg_res.exit_code == 2
    assert "fixture-env-secret" not in corrupt_cfg_res.stderr

    # Missing-run lookup with a credential in --run-id must never echo it (existing or missing DB).
    for db_target in (corrupt_trace_gen.repo.db.db_path, tmp_path / "does_not_exist.db"):
        missing_res = CliRunner().invoke(
            app,
            [
                "report",
                "--run-id",
                "run-fixture-env-secret",
                "--output",
                str(tmp_path / "reports_missing_secret"),
                "--db-path",
                str(db_target),
                "--prompts-dir",
                str(generator.prompts_dir),
                "--datasets-dir",
                str(generator.datasets_dir),
            ],
        )
        assert missing_res.exit_code == 2
        assert "fixture-env-secret" not in missing_res.stderr

    # Underscore-prefixed GitHub token absent from env must still be redacted in decoder errors.
    ghp_trace_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "corrupt_ghp_tid.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    ghp_trace_gen.repo.db.migrate()
    ghp_trace_run = _record(ghp_trace_gen, [BASE])
    _row(
        ghp_trace_gen,
        ghp_trace_run,
        BASE,
        task_id="task_ghp_fixtureUnderscoreToken",
        trial_index=1,
    )
    with ghp_trace_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE task_results SET trace_json = '{' WHERE run_id = ?",
            (ghp_trace_run.run_id,),
        )
    ghp_trace_res = _report_cli(ghp_trace_gen, tmp_path / "reports_corrupt_ghp_tid")
    assert ghp_trace_res.exit_code == 2
    assert "fixtureUnderscoreToken" not in ghp_trace_res.stderr
    assert "trial 1" in ghp_trace_res.stderr

    # Observed variant absent from an explicit variant_hashes plan must be rejected.
    unplanned_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "unplanned_variant.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    unplanned_gen.repo.db.migrate()
    unplanned_run = _record(unplanned_gen, [BASE])
    _row(unplanned_gen, unplanned_run, BASE, passed_one_shot=True, input_tokens=200)
    ablation_sha = load_all_variants(generator.prompts_dir)[ABLATION].content_sha256
    unplanned_gen.repo.upsert_task_result(
        TaskResultRecord.model_validate(
            {
                "run_id": unplanned_run.run_id,
                "variant_id": ABLATION,
                "variant_sha256": ablation_sha,
                "task_id": "task-1",
                "trial_index": 0,
                "status": "ok",
                "passed_one_shot": True,
                "input_tokens": 50,
                "output_tokens": 10,
            }
        )
    )
    unplanned_res = _report_cli(unplanned_gen, tmp_path / "reports_unplanned_variant")
    assert unplanned_res.exit_code == 2
    assert "Inconsistent prompt hash" in unplanned_res.stderr

    # Unclosed braced ODBC password must fail closed (omitting the excerpt).
    unclosed_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "unclosed_odbc.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    unclosed_gen.repo.db.migrate()
    unclosed_run = _record(unclosed_gen, [BASE])
    _row(
        unclosed_gen,
        unclosed_run,
        BASE,
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": "Driver={ODBC};PWD={unclosedFirst\nunclosedSecond",
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    unclosed_paths = unclosed_gen.generate(output_dir=tmp_path / "unclosed_odbc_reports")
    for text in (
        unclosed_paths.metrics_json_path.read_text(),
        unclosed_paths.variant_paths[BASE].read_text(),
    ):
        assert "unclosedFirst" not in text
        assert "unclosedSecond" not in text

    # Unexpected file or symlink with a credential in its name must not echo it on stderr.
    extra_dir = unclosed_paths.run_dir
    extra_file = extra_dir / "task_ghp_fixtureFilenameValue"
    extra_file.write_text("stray")
    extra_res = _report_cli(unclosed_gen, tmp_path / "unclosed_odbc_reports")
    assert extra_res.exit_code == 2
    assert "Unexpected report artifact" in extra_res.stderr
    assert "fixtureFilenameValue" not in extra_res.stderr
    extra_file.unlink()
    sym_file = extra_dir / "link_ghp_fixtureSymlinkValue"
    sym_file.symlink_to(unclosed_paths.summary_path)
    sym_res = _report_cli(unclosed_gen, tmp_path / "unclosed_odbc_reports")
    assert sym_res.exit_code == 2
    assert "symbolic link" in sym_res.stderr
    assert "fixtureSymlinkValue" not in sym_res.stderr

    # Trials outside the recorded eval plan (unplanned task_id or trial_index) must be rejected.
    plan_db = tmp_path / "plan_bounds.db"
    plan_settings = Settings(
        db_path=plan_db,
        prompts_dir=generator.prompts_dir,
        datasets_dir=generator.datasets_dir,
    )
    suite = load_benchmark_suite(generator.datasets_dir)
    loaded = load_all_variants(generator.prompts_dir)
    plan_summary = EvalEngine(plan_settings).run(
        suite,
        {BASE: loaded[BASE], ABLATION: loaded[ABLATION]},
        provider="mock",
        runs_per_task=1,
        task_ids=[suite.tasks[0].task_id],
    )
    plan_gen = ReportGenerator(
        PlaybookRepository(Database(plan_db)),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    with plan_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE task_results SET task_id = 'unplanned-task', trial_index = 14 WHERE run_id = ?",
            (plan_summary.run.run_id,),
        )
    plan_res = _report_cli(plan_gen, tmp_path / "plan_bounds_reports")
    assert plan_res.exit_code == 2
    assert "planned task/trial range" in plan_res.stderr

    # Completed run with missing planned task fails; interrupted run still renders partial report.
    cov_db = tmp_path / "plan_coverage.db"
    cov_settings = Settings(
        db_path=cov_db,
        prompts_dir=generator.prompts_dir,
        datasets_dir=generator.datasets_dir,
    )
    cov_summary = EvalEngine(cov_settings).run(
        suite,
        {BASE: loaded[BASE], ABLATION: loaded[ABLATION]},
        provider="mock",
        runs_per_task=1,
        task_ids=[suite.tasks[0].task_id, suite.tasks[1].task_id],
    )
    cov_gen = ReportGenerator(
        PlaybookRepository(Database(cov_db)),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    with cov_gen.repo.db.connect() as conn:
        conn.execute(
            "DELETE FROM task_results WHERE run_id = ? AND task_id = ?",
            (cov_summary.run.run_id, suite.tasks[1].task_id),
        )
    cov_completed = _report_cli(cov_gen, tmp_path / "cov_completed_reports")
    assert cov_completed.exit_code == 2
    assert "does not cover all planned tasks and trials" in cov_completed.stderr
    with cov_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE eval_runs SET status = 'aborted_budget' WHERE run_id = ?",
            (cov_summary.run.run_id,),
        )
    cov_aborted = _report_cli(cov_gen, tmp_path / "cov_aborted_reports")
    assert cov_aborted.exit_code == 0, cov_aborted.output

    # Variant excluded by plan.variant_ids must be rejected even when present in variant_hashes.
    excl_db = tmp_path / "plan_excl_variant.db"
    excl_settings = Settings(
        db_path=excl_db,
        prompts_dir=generator.prompts_dir,
        datasets_dir=generator.datasets_dir,
    )
    excl_summary = EvalEngine(excl_settings).run(
        suite,
        {BASE: loaded[BASE], ABLATION: loaded[ABLATION]},
        provider="mock",
        runs_per_task=1,
        task_ids=[suite.tasks[0].task_id],
    )
    excl_gen = ReportGenerator(
        PlaybookRepository(Database(excl_db)),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    excl_run = excl_gen.repo.get_eval_run(excl_summary.run.run_id)
    assert excl_run is not None
    excl_run.config_json["plan"]["variant_ids"] = [BASE]
    excl_gen.repo.upsert_eval_run(excl_run)
    excl_res = _report_cli(excl_gen, tmp_path / "excl_variant_reports")
    assert excl_res.exit_code == 2

    # A timed-out trial with passed_one_shot=True must be rejected by validate_trial.
    timeout_pass_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "timeout_pass.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    timeout_pass_gen.repo.db.migrate()
    timeout_pass_run = _record(timeout_pass_gen, [BASE])
    _row(
        timeout_pass_gen,
        timeout_pass_run,
        BASE,
        status="timeout",
        passed_one_shot=True,
        error_count=1,
    )
    timeout_pass_res = _report_cli(timeout_pass_gen, tmp_path / "timeout_pass_reports")
    assert timeout_pass_res.exit_code == 2
    assert "passed_one_shot requires status=ok" in timeout_pass_res.stderr

    # An ok trial with passed_one_shot=True and a failed assertion outcome must be rejected.
    contradict_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "contradict_assertion.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    contradict_gen.repo.db.migrate()
    contradict_run = _record(contradict_gen, [BASE])
    _row(
        contradict_gen,
        contradict_run,
        BASE,
        status="ok",
        passed_one_shot=True,
        trace_json={
            "assertion_outcomes": [{"kind": "exact", "detail": "mismatch", "passed": False}]
        },
    )
    contradict_res = _report_cli(contradict_gen, tmp_path / "contradict_reports")
    assert contradict_res.exit_code == 2
    assert "passed_one_shot contradicts failed assertion_outcomes" in contradict_res.stderr

    # Baseline selection must respect plan.variant_ids order when variant_hashes is absent.
    order_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "plan_order.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    order_gen.repo.db.migrate()
    order_run = _record(order_gen, ["baseline_z_v1", "baseline_a_v1"])
    del order_run.config_json["variant_hashes"]
    order_run.config_json["plan"] = {
        "variant_ids": ["baseline_z_v1", "baseline_a_v1"],
        "task_ids": ["task-1"],
        "runs_per_task": 1,
    }
    order_gen.repo.upsert_eval_run(order_run)
    for vid in ("baseline_a_v1", "baseline_z_v1"):
        order_gen.repo.upsert_task_result(
            TaskResultRecord.model_validate(
                {
                    "run_id": order_run.run_id,
                    "variant_id": vid,
                    "variant_sha256": hashlib.sha256(vid.encode()).hexdigest(),
                    "task_id": "task-1",
                    "trial_index": 0,
                    "status": "ok",
                    "passed_one_shot": True,
                    "input_tokens": 50,
                    "output_tokens": 10,
                }
            )
        )
    order_bundle = order_gen.build(order_run.run_id)
    assert order_bundle.baseline_variant_id == "baseline_z_v1"

    # Large runs_per_task in an incomplete completed-run archive must reject in O(1) memory.
    huge_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "huge_runs_per_task.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    huge_gen.repo.db.migrate()
    huge_run = _record(huge_gen, [BASE])
    huge_run.runs_per_task = 10_000_000
    huge_run.config_json["plan"] = {
        "variant_ids": [BASE],
        "task_ids": ["task-1"],
        "runs_per_task": 10_000_000,
    }
    huge_gen.repo.upsert_eval_run(huge_run)
    with huge_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE eval_runs SET runs_per_task = 10000000 WHERE run_id = ?",
            (huge_run.run_id,),
        )
    _row(huge_gen, huge_run, BASE, task_id="task-1", trial_index=0, passed_one_shot=True)
    huge_res = _report_cli(huge_gen, tmp_path / "huge_runs_reports")
    assert huge_res.exit_code == 2
    assert "does not cover all planned tasks and trials" in huge_res.stderr

    # Contradictory passed_all and intent_score_source/value combinations must be rejected.
    for case_name, row_kwargs, expected_msg in (
        (
            "passed_all_false",
            {"status": "ok", "passed_one_shot": True, "trace_json": {"passed_all": False}},
            "passed_all contradicts passed_one_shot",
        ),
        (
            "passed_all_nonbool",
            {"status": "ok", "passed_one_shot": True, "trace_json": {"passed_all": "yes"}},
            "passed_all",
        ),
        (
            "passed_all_false_with_all_passing_outcomes",
            {
                "status": "ok",
                "passed_one_shot": False,
                "trace_json": {
                    "passed_all": False,
                    "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
                },
            },
            "passed_all contradicts assertion_outcomes",
        ),
        (
            "assertion_outcome_string_false",
            {
                "status": "ok",
                "passed_one_shot": True,
                "trace_json": {
                    "passed_all": True,
                    "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": "false"}],
                },
            },
            "assertion_outcomes.passed",
        ),
        (
            "missing_intent_with_value",
            {
                "status": "ok",
                "passed_one_shot": True,
                "trace_json": {"intent_score_source": "missing", "intent_score_value": 1},
            },
            "intent_score_source=missing contradicts intent_score_value",
        ),
        (
            "judge_intent_without_value",
            {
                "status": "ok",
                "passed_one_shot": True,
                "trace_json": {"intent_score_source": "judge", "intent_score_value": None},
            },
            "intent_score_source requires intent_score_value",
        ),
        (
            "tool_selection_below_correct",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 1,
                "trace_json": {
                    "tool_calls_selection_correct": 0,
                    "tool_calls_argument_valid": 1,
                },
            },
            "tool_calls_selection_correct < tool_calls_correct",
        ),
        (
            "tool_argument_below_correct",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 1,
                "trace_json": {
                    "tool_calls_selection_correct": 1,
                    "tool_calls_argument_valid": 0,
                },
            },
            "tool_calls_argument_valid < tool_calls_correct",
        ),
        (
            "tool_selection_rate_contradicts_count",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 0,
                "trace_json": {
                    "tool_calls_selection_correct": 0,
                    "tool_selection_accuracy": 1.0,
                },
            },
            "tool_selection_accuracy contradicts tool_calls_selection_correct",
        ),
        (
            "tool_argument_rate_contradicts_count",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 0,
                "trace_json": {
                    "tool_calls_argument_valid": 0,
                    "argument_validity_rate": 1.0,
                },
            },
            "argument_validity_rate contradicts tool_calls_argument_valid",
        ),
        (
            "tool_selection_rate_non_integer_count",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 0,
                "trace_json": {"tool_selection_accuracy": 0.5},
            },
            "tool_selection_accuracy non-integer tool count",
        ),
        (
            "passed_one_shot_false_with_passing_outcomes_no_passed_all",
            {
                "status": "ok",
                "passed_one_shot": False,
                "trace_json": {
                    "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
                },
            },
            "passed_one_shot contradicts assertion_outcomes",
        ),
        (
            "tool_error_with_zero_error_count",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 0,
                "error_count": 0,
            },
            "error_count < tool_calls_total - tool_calls_correct",
        ),
        (
            "inflated_error_count_with_passing_outcomes",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 0,
                "tool_calls_correct": 0,
                "error_count": 1,
                "trace_json": {
                    "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
                },
            },
            "error_count contradicts tool_calls/assertion_outcomes/status",
        ),
        (
            "inflated_error_count_passing_without_outcomes",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 0,
                "tool_calls_correct": 0,
                "error_count": 1,
            },
            "error_count contradicts passing trial",
        ),
        (
            "tool_calls_list_exceeds_total",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 1,
                "trace_json": {
                    "tool_calls": [
                        {"tool": "read_file", "is_error": False},
                        {"tool": "write_file", "is_error": False},
                    ],
                },
            },
            "tool_calls exceeds tool_calls_total",
        ),
        (
            "tool_calls_contradicts_tool_call_facts",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 2,
                "tool_calls_correct": 2,
                "trace_json": {
                    "tool_calls": [{"tool": "read_file", "is_error": False}],
                    "tool_call_facts": [
                        {"tool": "write_file", "is_error": False},
                        {"tool": "read_file", "is_error": False},
                    ],
                },
            },
            "tool_calls contradicts tool_call_facts",
        ),
        (
            "tool_calls_malformed_is_error_string",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 1,
                "tool_calls_correct": 1,
                "trace_json": {
                    "tool_calls": [{"tool": "read_file", "is_error": "true"}],
                    "tool_call_facts": [{"tool": "read_file", "is_error": False}],
                },
            },
            "tool_calls.is_error",
        ),
        (
            "tool_call_facts_arguments_valid_contradicts_counters",
            {
                "status": "ok",
                "passed_one_shot": True,
                "tool_calls_total": 2,
                "tool_calls_correct": 2,
                "trace_json": {
                    "tool_calls_argument_valid": 2,
                    "tool_call_facts": [
                        {"tool": "read_file", "is_error": False, "arguments_valid": True},
                        {"tool": "write_file", "is_error": False, "arguments_valid": False},
                    ],
                },
            },
            "tool_calls_argument_valid contradicts tool_call_facts.arguments_valid",
        ),
        (
            "partial_tool_call_facts_contradicts_argument_validity_rate",
            {
                "status": "ok",
                "passed_one_shot": False,
                "tool_calls_total": 2,
                "tool_calls_correct": 1,
                "error_count": 1,
                "trace_json": {
                    "argument_validity_rate": 1.0,
                    "tool_call_facts": [
                        {"tool": "write_file", "is_error": False, "arguments_valid": False},
                    ],
                },
            },
            "argument_validity_rate contradicts tool_call_facts.arguments_valid",
        ),
        (
            "partial_tool_call_facts_true_contradicts_zero_argument_valid_count",
            {
                "status": "ok",
                "passed_one_shot": False,
                "tool_calls_total": 2,
                "tool_calls_correct": 0,
                "error_count": 2,
                "trace_json": {
                    "tool_calls_argument_valid": 0,
                    "tool_call_facts": [
                        {"tool": "read_file", "is_error": False, "arguments_valid": True},
                    ],
                },
            },
            "tool_calls_argument_valid contradicts tool_call_facts.arguments_valid",
        ),
        (
            "failed_judge_contradicts_explicit_judge_score",
            {
                "status": "ok",
                "passed_one_shot": True,
                "trace_json": {
                    "judge_status": "error",
                    "intent_score_source": "judge",
                    "intent_score_value": 1.0,
                },
            },
            "judge_status contradicts intent_score_source=judge",
        ),
        (
            "nonempty_judge_error_contradicts_explicit_judge_score",
            {
                "status": "ok",
                "passed_one_shot": True,
                "trace_json": {
                    "judge_status": "ok",
                    "judge_error": "timeout",
                    "intent_score_source": "judge",
                    "intent_score_value": 1.0,
                },
            },
            "judge_error contradicts intent_score_source=judge",
        ),
    ):
        inv_gen = ReportGenerator(
            PlaybookRepository(Database(tmp_path / f"inv_{case_name}.db")),
            generator.prompts_dir,
            generator.datasets_dir,
        )
        inv_gen.repo.db.migrate()
        inv_run = _record(inv_gen, [BASE])
        _row(inv_gen, inv_run, BASE, **row_kwargs)
        inv_res = _report_cli(inv_gen, tmp_path / f"inv_reports_{case_name}")
        assert inv_res.exit_code == 2
        assert expected_msg in " ".join(inv_res.stderr.split())

    # Contradictory variant_categories on a hash-matched manifest must be rejected.
    cat_conflict_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "cat_manifest_conflict.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    cat_conflict_gen.repo.db.migrate()
    cat_conflict_run = _record(cat_conflict_gen, [ABLATION])
    cat_conflict_run.config_json["variant_categories"] = {ABLATION: "baseline"}
    cat_conflict_gen.repo.upsert_eval_run(cat_conflict_run)
    _row(cat_conflict_gen, cat_conflict_run, ABLATION, passed_one_shot=True)
    cat_conflict_res = _report_cli(cat_conflict_gen, tmp_path / "cat_manifest_conflict_reports")
    assert cat_conflict_res.exit_code == 2
    assert "Conflicting variant_categories entry" in " ".join(cat_conflict_res.stderr.split())

    # Persisted category or expected_tools contradicting a hash-matched suite must be rejected.
    matched_task = suite.tasks[0]
    matched_suite_hash = hashlib.sha256(
        json.dumps(suite.model_dump(mode="json"), sort_keys=True, ensure_ascii=True).encode()
    ).hexdigest()
    assert matched_task.category == "multi_step_tools" and matched_task.expected_tools
    for case_name, bad_trace, expected_err in (
        (
            "suite_cat_conflict",
            {"category": "long_context", "expected_tools": matched_task.expected_tools},
            "Conflicting historical category metadata",
        ),
        (
            "suite_tools_conflict",
            {"category": matched_task.category, "expected_tools": []},
            "Conflicting historical expected_tools metadata",
        ),
        (
            "zero_call_score_contradicts_expected_tools",
            {
                "category": matched_task.category,
                "expected_tools": matched_task.expected_tools,
                "tool_selection_accuracy": 1.0,
            },
            "Conflicting historical expected_tools metadata",
        ),
    ):
        sc_gen = ReportGenerator(
            PlaybookRepository(Database(tmp_path / f"{case_name}.db")),
            generator.prompts_dir,
            generator.datasets_dir,
        )
        sc_gen.repo.db.migrate()
        sc_run = _record(sc_gen, [BASE])
        sc_run.config_json["suite_version"] = suite.version
        sc_run.config_json["suite_sha256"] = matched_suite_hash
        sc_gen.repo.upsert_eval_run(sc_run)
        _row(
            sc_gen,
            sc_run,
            BASE,
            task_id=matched_task.task_id,
            passed_one_shot=True,
            trace_json=bad_trace,
        )
        sc_res = _report_cli(sc_gen, tmp_path / f"reports_{case_name}")
        assert sc_res.exit_code == 2
        assert expected_err in " ".join(sc_res.stderr.split())

    # Unknown task_id must be rejected when the benchmark suite version and SHA-256 match.
    unk_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "unknown_task_matched_suite.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    unk_gen.repo.db.migrate()
    unk_run = _record(unk_gen, [BASE])
    unk_run.config_json["suite_version"] = suite.version
    unk_run.config_json["suite_sha256"] = matched_suite_hash
    unk_run.config_json["plan"] = {
        "variant_ids": [BASE],
        "task_ids": ["unknown-suite-task"],
        "runs_per_task": 1,
    }
    unk_gen.repo.upsert_eval_run(unk_run)
    _row(
        unk_gen,
        unk_run,
        BASE,
        task_id="unknown-suite-task",
        passed_one_shot=True,
        trace_json={"category": "code_edit"},
    )
    unk_res = _report_cli(unk_gen, tmp_path / "reports_unknown_task_matched_suite")
    assert unk_res.exit_code == 2
    assert "absent from the matched benchmark suite" in " ".join(unk_res.stderr.split())

    # Scheme-relative nested Slack webhook in an archived evidence URL must be suppressed.
    nested_hook_prompts = tmp_path / "prompts_nested_hook"
    shutil.copytree(generator.prompts_dir, nested_hook_prompts)
    nh_manifest = load_all_variants(nested_hook_prompts)[ABLATION].manifest_path
    nh_data = yaml.safe_load(nh_manifest.read_text())
    nh_id = "e1" * 32
    nh_bare_id = "e2" * 32
    nh_safe_id = "e3" * 32
    nh_share_id = "e4" * 32
    nh_share_safe_id = "e5" * 32
    nh_pct_host_id = "e6" * 32
    nh_lead_safe_q_id = "e7" * 32
    nh_lead_safe_f_id = "e8" * 32
    nh_lead_bad_q_id = "e9" * 32
    nh_lead_bad_f_id = "ea" * 32
    nh_enc_frag_id = "eb" * 32
    nh_data["evidence_refs"] = [
        {"source_kind": "ingested_link", "ref_id": nh_id, "note": "Nested scheme-rel Slack hook"},
        {"source_kind": "ingested_link", "ref_id": nh_bare_id, "note": "Nested bare Slack hook"},
        {"source_kind": "ingested_link", "ref_id": nh_safe_id, "note": "Nested safe Slack docs"},
        {"source_kind": "ingested_link", "ref_id": nh_share_id, "note": "Share text Slack hook"},
        {
            "source_kind": "ingested_link",
            "ref_id": nh_share_safe_id,
            "note": "Share text safe Slack docs",
        },
        {"source_kind": "ingested_link", "ref_id": nh_pct_host_id, "note": "Pct-encoded host hook"},
        {"source_kind": "ingested_link", "ref_id": nh_lead_safe_q_id, "note": "Lead safe query"},
        {"source_kind": "ingested_link", "ref_id": nh_lead_safe_f_id, "note": "Lead safe frag"},
        {"source_kind": "ingested_link", "ref_id": nh_lead_bad_q_id, "note": "Lead bad query"},
        {"source_kind": "ingested_link", "ref_id": nh_lead_bad_f_id, "note": "Lead bad frag"},
        {
            "source_kind": "ingested_link",
            "ref_id": nh_enc_frag_id,
            "note": "Encoded fragment param",
        },
    ]
    nh_manifest.write_text(yaml.safe_dump(nh_data, sort_keys=False))
    nh_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "nested_hook.db")),
        nested_hook_prompts,
        generator.datasets_dir,
    )
    nh_gen.repo.db.migrate()
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_id,
            original_url=(
                "https://example.org/login?"
                "next=%2F%2Fhooks.slack.com%2Fservices%2FT0%2FB0%2FFixtureNestedSlack"
            ),
        )
    )
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_bare_id,
            original_url=(
                "https://example.org/login?"
                "next=hooks.slack.com%2Fservices%2FT0%2FB0%2FFixtureBareSlack"
            ),
        )
    )
    nh_safe_url = "https://example.org/login?next=hooks.slack.com%2Fdocs%2Fwebhooks"
    nh_gen.repo.upsert_link(LinkRecord(url_hash=nh_safe_id, original_url=nh_safe_url))
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_share_id,
            original_url=(
                "https://example.org/share?"
                "text=See%20https%3A%2F%2Fhooks.slack.com%2Fservices%2FT0%2FB0%2FFixtureShare"
            ),
        )
    )
    nh_share_safe_url = (
        "https://example.org/share?text=See%20https%3A%2F%2Fhooks.slack.com%2Fdocs%2Fwebhooks"
    )
    nh_gen.repo.upsert_link(LinkRecord(url_hash=nh_share_safe_id, original_url=nh_share_safe_url))
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_pct_host_id,
            original_url="https://%68ooks.slack.com/services/T0/B0/FixturePctHost",
        )
    )
    nh_lead_safe_q_url = (
        "https://example.org/share?"
        "text=https%3A%2F%2Fhooks.slack.com%2Fdocs%2Fwebhooks%20for%20details"
    )
    nh_gen.repo.upsert_link(LinkRecord(url_hash=nh_lead_safe_q_id, original_url=nh_lead_safe_q_url))
    nh_lead_safe_f_url = (
        "https://example.org/share#https%3A%2F%2Fhooks.slack.com%2Fdocs%2Fwebhooks%20for%20details"
    )
    nh_gen.repo.upsert_link(LinkRecord(url_hash=nh_lead_safe_f_id, original_url=nh_lead_safe_f_url))
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_lead_bad_q_id,
            original_url=(
                "https://example.org/share?"
                "text=https%3A%2F%2Fhooks.slack.com%2Fservices%2FT0%2FB0%2FFixtureLeadHook"
                "%20for%20details"
            ),
        )
    )
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_lead_bad_f_id,
            original_url=(
                "https://example.org/share#"
                "https%3A%2F%2Fhooks.slack.com%2Fservices%2FT0%2FB0%2FFixtureFragHook"
                "%20for%20details"
            ),
        )
    )
    nh_gen.repo.upsert_link(
        LinkRecord(
            url_hash=nh_enc_frag_id,
            original_url="https://example.org/app#access_token%3DFixtureFragment",
        )
    )
    nh_run = _record(nh_gen, [ABLATION])
    _row(
        nh_gen,
        nh_run,
        ABLATION,
        passed_one_shot=True,
        trace_json={
            "final_output": (
                "https://%68ooks.slack.com/services/T0/B0/FixturePctOut "
                "%68ooks.slack.com/services/T0/B0/FixturePctSchemeless "
                "\uff48ooks.slack.com/services/T0/B0/FixtureFullwidthSchemeless "
                "endpoint=hooks.slack.com/services/T0/B0/FixtureAssignHook "
                "docs=hooks.slack.com/docs/webhooks"
            )
        },
    )
    _row(
        nh_gen,
        nh_run,
        ABLATION,
        task_id="task-italic-form-hook",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "_hooks.slack.com/services/T0/B0/FixtureItalic_ "
                "format=text/plain&endpoint=hooks.slack.com/services/T0/B0/FixtureForm "
                "https://hooks.slack.com/triggers/T0/123/FixtureTriggerHook "
                "format=text/plain&docs=hooks.slack.com/docs/webhooks"
            ),
        },
    )
    nh_out = tmp_path / "reports_nested_hook"
    nh_res = _report_cli(nh_gen, nh_out)
    assert nh_res.exit_code == 0, nh_res.stderr
    nh_run_dir = nh_out / nh_run.run_id
    nh_raw = (nh_run_dir / "metrics.json").read_text()
    nh_md = (nh_run_dir / "variants" / f"{ABLATION}.md").read_text()
    nh_bundle = RunReportBundle.model_validate_json(nh_raw)
    refs = nh_bundle.variants[0].evidence_refs
    assert refs[0].ref_id == nh_id and refs[0].url is None
    assert refs[1].ref_id == nh_bare_id and refs[1].url is None
    assert refs[2].url == nh_safe_url
    assert refs[3].ref_id == nh_share_id and refs[3].url is None
    assert refs[4].url == nh_share_safe_url
    assert refs[5].ref_id == nh_pct_host_id and refs[5].url is None
    assert refs[6].url == nh_lead_safe_q_url
    assert refs[7].url == nh_lead_safe_f_url
    assert refs[8].ref_id == nh_lead_bad_q_id and refs[8].url is None
    assert refs[9].ref_id == nh_lead_bad_f_id and refs[9].url is None
    assert refs[10].ref_id == nh_enc_frag_id and refs[10].url is None
    assert "docs=hooks.slack.com/docs/webhooks" in nh_raw
    assert "docs=hooks.slack.com/docs/webhooks" in nh_md
    assert "format=text/plain&docs=hooks.slack.com/docs/webhooks" in nh_raw
    assert "format=text/plain&amp;docs=hooks.slack.com/docs/webhooks" in nh_md
    for secret in (
        "FixtureNestedSlack",
        "FixtureBareSlack",
        "FixtureShare",
        "FixturePctHost",
        "FixturePctOut",
        "FixturePctSchemeless",
        "FixtureFullwidthSchemeless",
        "FixtureAssignHook",
        "FixtureItalic",
        "FixtureForm",
        "FixtureTriggerHook",
        "FixtureLeadHook",
        "FixtureFragHook",
        "FixtureFragment",
    ):
        assert secret not in nh_raw
        assert secret not in nh_md

    # Historical zero-call trial with only argument_validity_rate=1.0 preserves 1.0, and
    # conflicting zero-call rates are rejected.
    z_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "zero_call_avr_only.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    z_gen.repo.db.migrate()
    z_run = _record(z_gen, [BASE])
    _row(
        z_gen,
        z_run,
        BASE,
        task_id="legacy-avr-only",
        passed_one_shot=True,
        tool_calls_total=0,
        tool_calls_correct=0,
        trace_json={"category": "code_edit", "argument_validity_rate": 1.0},
    )
    z_out = tmp_path / "reports_zero_call_avr_only"
    z_res = _report_cli(z_gen, z_out)
    assert z_res.exit_code == 0, z_res.stderr
    z_bundle = RunReportBundle.model_validate_json(
        (z_out / z_run.run_id / "metrics.json").read_text()
    )
    assert z_bundle.variants[0].metrics.argument_validity_rate == 1.0
    assert z_bundle.variants[0].metrics.tool_selection_accuracy == 1.0

    z_conflict_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "zero_call_rate_conflict.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    z_conflict_gen.repo.db.migrate()
    z_conflict_run = _record(z_conflict_gen, [BASE])
    _row(
        z_conflict_gen,
        z_conflict_run,
        BASE,
        task_id="legacy-rate-conflict",
        passed_one_shot=True,
        tool_calls_total=0,
        tool_calls_correct=0,
        trace_json={
            "category": "code_edit",
            "tool_selection_accuracy": 1.0,
            "argument_validity_rate": 0.0,
        },
    )
    z_conflict_res = _report_cli(z_conflict_gen, tmp_path / "reports_zero_call_rate_conflict")
    assert z_conflict_res.exit_code == 2
    assert "Conflicting historical expected_tools metadata" in " ".join(
        z_conflict_res.stderr.split()
    )

    # Historical trial with only component rates (no count fields) reconstructs exact counts.
    rate_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "rate_only_tools.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    rate_gen.repo.db.migrate()
    rate_run = _record(rate_gen, [BASE])
    _row(
        rate_gen,
        rate_run,
        BASE,
        passed_one_shot=False,
        tool_calls_total=1,
        tool_calls_correct=0,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "tool_selection_accuracy": 1.0,
            "argument_validity_rate": 1.0,
        },
    )
    rate_bundle = rate_gen.build(rate_run.run_id)
    assert rate_bundle.variants[0].metrics.tool_call_accuracy == 0.0
    assert rate_bundle.variants[0].metrics.tool_selection_accuracy == 1.0
    assert rate_bundle.variants[0].metrics.argument_validity_rate == 1.0

    # Historical run without variant_instruction_hashes on a multi-override manifest still matches
    # the manifest hash, but marks instructions unverified and omits rendered_prompt.
    tc_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "tool_calling_playbook.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    tc_gen.repo.db.migrate()
    tc_run = _record(tc_gen, [TIE])
    _row(tc_gen, tc_run, TIE, passed_one_shot=True, input_tokens=50, output_tokens=20)
    tc_hist_out = tmp_path / "reports_tool_calling_historical"
    tc_hist_res = _report_cli(tc_gen, tc_hist_out)
    assert tc_hist_res.exit_code == 0, tc_hist_res.stderr
    tc_hist_bundle = RunReportBundle.model_validate_json(
        (tc_hist_out / tc_run.run_id / "metrics.json").read_text()
    )
    tc_hist_summary = (tc_hist_out / tc_run.run_id / "summary.md").read_text()
    tc_hist_variant_md = (tc_hist_out / tc_run.run_id / "variants" / f"{TIE}.md").read_text()
    tc_loaded = load_all_variants(generator.prompts_dir)[TIE]
    assert tc_hist_bundle.variants[0].manifest_hash_matches is True
    assert tc_hist_bundle.variants[0].instructions_verified is False
    assert tc_hist_bundle.variants[0].target_dimensions == tc_loaded.manifest.target_dimensions
    assert len(tc_hist_bundle.variants[0].target_dimensions) > 0
    assert len(tc_hist_bundle.variants[0].evidence_refs) == len(tc_loaded.manifest.evidence_refs)
    assert len(tc_hist_bundle.variants[0].evidence_refs) > 0
    assert "| Current manifest hash matches | True |" in tc_hist_variant_md
    assert "| Evaluated instructions verified | False |" in tc_hist_variant_md
    assert tc_hist_bundle.recommended_playbook is not None
    assert tc_hist_bundle.recommended_playbook.manifest_hash_matches is True
    assert tc_hist_bundle.recommended_playbook.instructions_verified is False
    assert tc_hist_bundle.recommended_playbook.rendered_prompt is None
    assert tc_hist_bundle.recommended_playbook.omission_reason is not None
    assert "tool description override order" in tc_hist_bundle.recommended_playbook.omission_reason
    assert "tool description override order" in tc_hist_summary
    assert "manifest is missing" not in tc_hist_summary

    # With variant_instruction_hashes recorded, recommended_playbook exports full canonical
    # system_instructions (including tool_descriptions_override) and omits if an override
    # holds a credential.
    tc_expected_prompt = system_instructions(tc_loaded)
    tc_run.config_json["variant_instruction_hashes"] = {
        TIE: hashlib.sha256(tc_expected_prompt.encode()).hexdigest()
    }
    tc_gen.repo.upsert_eval_run(tc_run)
    tc_out = tmp_path / "reports_tool_calling_playbook"
    tc_res = _report_cli(tc_gen, tc_out)
    assert tc_res.exit_code == 0, tc_res.stderr
    tc_bundle = RunReportBundle.model_validate_json(
        (tc_out / tc_run.run_id / "metrics.json").read_text()
    )
    tc_summary = (tc_out / tc_run.run_id / "summary.md").read_text()
    assert tc_bundle.variants[0].manifest_hash_matches is True
    assert tc_bundle.variants[0].instructions_verified is True
    assert tc_bundle.recommended_playbook is not None
    assert tc_bundle.recommended_playbook.manifest_hash_matches is True
    assert tc_bundle.recommended_playbook.instructions_verified is True
    assert tc_bundle.recommended_playbook.rendered_prompt == tc_expected_prompt
    assert "Tool descriptions" in tc_expected_prompt
    for tool_name, override_text in tc_loaded.manifest.tool_descriptions_override.items():
        assert f"- {tool_name}: {override_text}" in tc_summary

    tc_secret_prompts = tmp_path / "prompts_tool_desc_secret"
    shutil.copytree(generator.prompts_dir, tc_secret_prompts)
    tc_manifest_path = load_all_variants(tc_secret_prompts)[TIE].manifest_path
    tc_manifest_data = yaml.safe_load(tc_manifest_path.read_text())
    first_tool = next(iter(tc_manifest_data["tool_descriptions_override"]))
    tc_manifest_data["tool_descriptions_override"][first_tool] = (
        "Use key AIzaSyFixtureGeminiOverrideKey123456"
    )
    tc_manifest_path.write_text(yaml.safe_dump(tc_manifest_data, sort_keys=False))
    tcs_loaded = load_all_variants(tc_secret_prompts)[TIE]
    tcs_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "tool_calling_secret.db")),
        tc_secret_prompts,
        generator.datasets_dir,
    )
    tcs_gen.repo.db.migrate()
    tcs_run = _record(tcs_gen, [TIE])
    tcs_run.config_json["variant_instruction_hashes"] = {
        TIE: hashlib.sha256(system_instructions(tcs_loaded).encode()).hexdigest()
    }
    tcs_gen.repo.upsert_eval_run(tcs_run)
    _row(
        tcs_gen,
        tcs_run,
        TIE,
        passed_one_shot=True,
        input_tokens=50,
        output_tokens=20,
        trace_json={
            "final_output": (
                "Key AIzaSyFixtureGeminiOutputKey1234567 and "
                "glpat-FixtureGitLabToken123 and glptt-FixtureGitLabTrigger123 "
                "and sk_live_FixtureStripeSecret123 and sb_secret_FixtureSupabaseSecret123"
            )
        },
    )
    _row(
        tcs_gen,
        tcs_run,
        TIE,
        task_id="task-docker-auth-config",
        passed_one_shot=True,
        input_tokens=50,
        output_tokens=20,
        trace_json={
            "category": "code_edit",
            "final_output": (
                '{"auths": {"https://index.docker.io/v1/": '
                '{"auth": "dXNlcjpGaXh0dXJlRG9ja2VyUGFzcw=="}}}\n'
                "client-key-data: Rml4dHVyZUt1YmVQcml2S2V5\n"
                "machine api.example.com login alice password FixtureNetrcPassword\n"
                "machine git.example.com\n"
                "  login alice\n"
                "  # staging comment\n"
                "  password FixtureNetrcCommentPass"
            ),
        },
    )
    _row(
        tcs_gen,
        tcs_run,
        TIE,
        task_id="task-netrc-quoted-and-escaped",
        passed_one_shot=True,
        input_tokens=50,
        output_tokens=20,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                'machine qa.example.com login "alice smith" password FixtureNetrcQuotedLogin\n'
                'machine prod.example.com login bob password "pass\\"FixtureNetrcEscSuffix"'
            ),
        },
    )
    _row(
        tcs_gen,
        tcs_run,
        TIE,
        task_id="task-k8s-secret-manifest",
        passed_one_shot=True,
        input_tokens=50,
        output_tokens=20,
        trace_json={
            "category": "long_context",
            "final_output": (
                "Here is the Kubernetes secret manifest.\n"
                "apiVersion: v1\n"
                "kind: Secret\n"
                "metadata:\n"
                "  name: regcred\n"
                "type: kubernetes.io/dockerconfigjson\n"
                "data:\n"
                "  .dockerconfigjson: FixtureK8sDockerConfigB64\n"
                "stringData:\n"
                "  custom_payload: FixtureK8sStringDataVal\n"
                "Apply it to the staging namespace."
            ),
        },
    )
    tcs_out = tmp_path / "reports_tool_calling_secret"
    tcs_res = _report_cli(tcs_gen, tcs_out)
    assert tcs_res.exit_code == 0, tcs_res.stderr
    tcs_raw = (tcs_out / tcs_run.run_id / "metrics.json").read_text()
    tcs_summary = (tcs_out / tcs_run.run_id / "summary.md").read_text()
    tcs_variant_md = (tcs_out / tcs_run.run_id / "variants" / f"{TIE}.md").read_text()
    tcs_bundle = RunReportBundle.model_validate_json(tcs_raw)
    assert tcs_bundle.variants[0].manifest_hash_matches is True
    assert tcs_bundle.recommended_playbook is not None
    assert tcs_bundle.recommended_playbook.manifest_hash_matches is True
    assert tcs_bundle.recommended_playbook.rendered_prompt is None
    assert tcs_bundle.recommended_playbook.omission_reason is not None
    assert "credential-like" in tcs_bundle.recommended_playbook.omission_reason
    for secret in (
        "AIzaSyFixtureGeminiOverrideKey123456",
        "AIzaSyFixtureGeminiOutputKey1234567",
        "glpat-FixtureGitLabToken123",
        "glptt-FixtureGitLabTrigger123",
        "sk_live_FixtureStripeSecret123",
        "sb_secret_FixtureSupabaseSecret123",
        "dXNlcjpGaXh0dXJlRG9ja2VyUGFzcw==",
        "Rml4dHVyZUt1YmVQcml2S2V5",
        "FixtureNetrcPassword",
        "FixtureNetrcCommentPass",
        "FixtureNetrcQuotedLogin",
        "FixtureNetrcEscSuffix",
        "FixtureK8sDockerConfigB64",
        "FixtureK8sStringDataVal",
    ):
        assert secret not in tcs_raw
        assert secret not in tcs_summary
        assert secret not in tcs_variant_md

    # Reversing tool_descriptions_override preserves canonical evaluated instructions; a drifted
    # recorded variant_instruction_hashes digest suppresses rendered_prompt as a hash mismatch.
    tc_rev_prompts = tmp_path / "prompts_tool_desc_reversed"
    shutil.copytree(generator.prompts_dir, tc_rev_prompts)
    rev_manifest_path = load_all_variants(tc_rev_prompts)[TIE].manifest_path
    rev_data = yaml.safe_load(rev_manifest_path.read_text())
    rev_data["tool_descriptions_override"] = dict(
        reversed(list(rev_data["tool_descriptions_override"].items()))
    )
    rev_manifest_path.write_text(yaml.safe_dump(rev_data, sort_keys=False))
    tc_engine_settings = Settings(db_path=tmp_path / "engine_inst_hash.db")
    tc_engine_suite = load_benchmark_suite(generator.datasets_dir)
    tc_engine_summary = EvalEngine(tc_engine_settings, use_judge=False).run(
        tc_engine_suite,
        {TIE: tc_loaded},
        "mock",
        1,
        task_ids=[tc_engine_suite.tasks[0].task_id],
    )
    tc_engine_repo = PlaybookRepository(Database(tc_engine_settings.db_path))
    tc_engine_run = tc_engine_repo.get_eval_run(tc_engine_summary.run.run_id)
    assert tc_engine_run is not None
    assert tc_engine_run.config_json["variant_instruction_hashes"][TIE] == (
        hashlib.sha256(tc_expected_prompt.encode()).hexdigest()
    )
    rev_gen = ReportGenerator(tc_engine_repo, tc_rev_prompts, generator.datasets_dir)
    rev_out = tmp_path / "reports_tool_desc_reversed"
    rev_res = _report_cli(rev_gen, rev_out)
    assert rev_res.exit_code == 0, rev_res.stderr
    rev_bundle = RunReportBundle.model_validate_json(
        (rev_out / tc_engine_run.run_id / "metrics.json").read_text()
    )
    assert rev_bundle.recommended_playbook is not None
    assert rev_bundle.recommended_playbook.manifest_hash_matches is True
    assert rev_bundle.recommended_playbook.rendered_prompt == tc_expected_prompt

    tc_engine_run.config_json["variant_instruction_hashes"][TIE] = "f" * 64
    tc_engine_repo.upsert_eval_run(tc_engine_run)
    drift_out = tmp_path / "reports_inst_hash_drift"
    drift_res = _report_cli(rev_gen, drift_out)
    assert drift_res.exit_code == 0, drift_res.stderr
    drift_bundle = RunReportBundle.model_validate_json(
        (drift_out / tc_engine_run.run_id / "metrics.json").read_text()
    )
    drift_summary = (drift_out / tc_engine_run.run_id / "summary.md").read_text()
    drift_variant_md = (drift_out / tc_engine_run.run_id / "variants" / f"{TIE}.md").read_text()
    assert drift_bundle.variants[0].manifest_hash_matches is True
    assert drift_bundle.variants[0].instructions_verified is False
    assert "| Current manifest hash matches | True |" in drift_variant_md
    assert "| Evaluated instructions verified | False |" in drift_variant_md
    assert drift_bundle.recommended_playbook is not None
    assert drift_bundle.recommended_playbook.manifest_hash_matches is True
    assert drift_bundle.recommended_playbook.instructions_verified is False
    assert drift_bundle.recommended_playbook.rendered_prompt is None
    assert "differ from the recorded instruction digest" in drift_summary
    assert "manifest is missing" not in drift_summary

    # Codex layered-skill runs export and verify provider-specific instructions (including
    # .playbook_skills/<name>.md) and reject older shared-only instruction digests.
    codex_variant_id = "opt_cache_layered_v1"
    codex_loaded = load_all_variants(generator.prompts_dir)[codex_variant_id]
    codex_expected = provider_instructions("codex-oauth", codex_loaded)
    assert ".playbook_skills/<name>.md" in codex_expected
    cx_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "codex_layered_playbook.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    cx_gen.repo.db.migrate()
    cx_run = _record(cx_gen, [codex_variant_id])
    cx_run.provider = "codex-oauth"
    cx_run.config_json["variant_instruction_hashes"] = {
        codex_variant_id: hashlib.sha256(codex_expected.encode()).hexdigest()
    }
    cx_gen.repo.upsert_eval_run(cx_run)
    with cx_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE eval_runs SET provider = ? WHERE run_id = ?",
            ("codex-oauth", cx_run.run_id),
        )
    _row(cx_gen, cx_run, codex_variant_id, passed_one_shot=True, input_tokens=50, output_tokens=20)
    cx_out = tmp_path / "reports_codex_layered"
    cx_res = _report_cli(cx_gen, cx_out)
    assert cx_res.exit_code == 0, cx_res.stderr
    cx_bundle = RunReportBundle.model_validate_json(
        (cx_out / cx_run.run_id / "metrics.json").read_text()
    )
    cx_summary = (cx_out / cx_run.run_id / "summary.md").read_text()
    assert cx_bundle.variants[0].manifest_hash_matches is True
    assert cx_bundle.recommended_playbook is not None
    assert cx_bundle.recommended_playbook.manifest_hash_matches is True
    assert cx_bundle.recommended_playbook.rendered_prompt == codex_expected
    assert ".playbook_skills/<name>.md" in cx_summary

    cx_run.config_json["variant_instruction_hashes"] = {
        codex_variant_id: hashlib.sha256(system_instructions(codex_loaded).encode()).hexdigest()
    }
    cx_gen.repo.upsert_eval_run(cx_run)
    cx_old_out = tmp_path / "reports_codex_shared_only_digest"
    cx_old_res = _report_cli(cx_gen, cx_old_out)
    assert cx_old_res.exit_code == 0, cx_old_res.stderr
    cx_old_bundle = RunReportBundle.model_validate_json(
        (cx_old_out / cx_run.run_id / "metrics.json").read_text()
    )
    cx_old_summary = (cx_old_out / cx_run.run_id / "summary.md").read_text()
    assert cx_old_bundle.variants[0].manifest_hash_matches is True
    assert cx_old_bundle.variants[0].instructions_verified is False
    assert cx_old_bundle.recommended_playbook is not None
    assert cx_old_bundle.recommended_playbook.manifest_hash_matches is True
    assert cx_old_bundle.recommended_playbook.instructions_verified is False
    assert cx_old_bundle.recommended_playbook.rendered_prompt is None
    assert cx_old_bundle.recommended_playbook.omission_reason is not None
    assert "shared instructions" in cx_old_bundle.recommended_playbook.omission_reason
    assert "shared instructions" in cx_old_summary

    # Agreeing shorter tool_calls + complete tool_call_facts uses the complete list for frequencies.
    tf_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "tool_freq_longer_facts.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    tf_gen.repo.db.migrate()
    tf_run = _record(tf_gen, [BASE])
    _row(
        tf_gen,
        tf_run,
        BASE,
        passed_one_shot=True,
        tool_calls_total=2,
        tool_calls_correct=2,
        trace_json={
            "tool_calls": [{"tool": "read_file", "is_error": False}],
            "tool_call_facts": [
                {"tool": "read_file", "is_error": False},
                {"tool": "write_file", "is_error": False},
            ],
        },
    )
    tf_out = tmp_path / "reports_tool_freq_longer_facts"
    tf_res = _report_cli(tf_gen, tf_out)
    assert tf_res.exit_code == 0, tf_res.stderr
    tf_bundle = RunReportBundle.model_validate_json(
        (tf_out / tf_run.run_id / "metrics.json").read_text()
    )
    assert tf_bundle.variants[0].tool_calls_by_name == {"read_file": 1, "write_file": 1}

    # Complete boolean tool_call_facts derive argument_validity_rate even when stored count/rate
    # are absent and tool_calls_correct=0.
    fav_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "facts_arg_valid_derived.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    fav_gen.repo.db.migrate()
    fav_run = _record(fav_gen, [BASE])
    _row(
        fav_gen,
        fav_run,
        BASE,
        passed_one_shot=False,
        tool_calls_total=2,
        tool_calls_correct=0,
        error_count=2,
        trace_json={
            "tool_call_facts": [
                {"tool": "read_file", "is_error": False, "arguments_valid": True},
                {"tool": "write_file", "is_error": False, "arguments_valid": True},
            ],
        },
    )
    fav_out = tmp_path / "reports_facts_arg_valid_derived"
    fav_res = _report_cli(fav_gen, fav_out)
    assert fav_res.exit_code == 0, fav_res.stderr
    fav_bundle = RunReportBundle.model_validate_json(
        (fav_out / fav_run.run_id / "metrics.json").read_text()
    )
    assert fav_bundle.variants[0].metrics.tool_call_accuracy == 0.0
    assert fav_bundle.variants[0].metrics.argument_validity_rate == 1.0

    # Partial tool_call_facts without stored count/rate leaves argument_validity_rate unavailable
    # (None) instead of reporting an impossible 0.0, and failed unscored historical judge trials
    # are excluded from intent_fulfillment_rate and judge coverage.
    paf_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "partial_facts_and_failed_judge.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    paf_gen.repo.db.migrate()
    paf_run = _record(paf_gen, [BASE])
    _row(
        paf_gen,
        paf_run,
        BASE,
        passed_one_shot=False,
        tool_calls_total=2,
        tool_calls_correct=0,
        error_count=2,
        trace_json={
            "judge_status": "error",
            "tool_call_facts": [
                {"tool": "read_file", "is_error": False, "arguments_valid": True},
            ],
        },
    )
    paf_out = tmp_path / "reports_partial_facts_and_failed_judge"
    paf_res = _report_cli(paf_gen, paf_out)
    assert paf_res.exit_code == 0, paf_res.stderr
    paf_bundle = RunReportBundle.model_validate_json(
        (paf_out / paf_run.run_id / "metrics.json").read_text()
    )
    assert paf_bundle.variants[0].metrics.argument_validity_rate is None
    assert any("argument_validity_rate is unavailable" in w for w in paf_bundle.warnings)
    assert paf_bundle.variants[0].metrics.intent_fulfillment_rate is None
    assert paf_bundle.variants[0].metrics.judge_scored_trials == 0
    assert paf_bundle.variants[0].metrics.judge_coverage_rate == 0.0

    # Historical trial with nonempty judge_error and no score source/value stays unscored even
    # when judge_status is "ok" or "deterministic".
    je_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "historical_judge_error_ok_status.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    je_gen.repo.db.migrate()
    je_run = _record(je_gen, [BASE])
    _row(
        je_gen,
        je_run,
        BASE,
        task_id="task-je-ok",
        passed_one_shot=True,
        trace_json={"judge_status": "ok", "judge_error": "timeout"},
    )
    _row(
        je_gen,
        je_run,
        BASE,
        task_id="task-je-det",
        passed_one_shot=True,
        trace_json={"judge_status": "deterministic", "judge_error": "judge failed"},
    )
    je_out = tmp_path / "reports_historical_judge_error_ok_status"
    je_res = _report_cli(je_gen, je_out)
    assert je_res.exit_code == 0, je_res.stderr
    je_bundle = RunReportBundle.model_validate_json(
        (je_out / je_run.run_id / "metrics.json").read_text()
    )
    assert je_bundle.variants[0].failure_taxonomy == {"judge_error": 2}
    assert je_bundle.variants[0].metrics.intent_fulfillment_rate is None
    assert je_bundle.variants[0].metrics.judge_scored_trials == 0
    assert je_bundle.variants[0].metrics.judge_coverage_rate == 0.0

    # Intent delta must be computed strictly over jointly scored (task_id, trial_index) pairs;
    # disjoint judge coverage yields None (N/A) instead of a bogus +100% gain.
    dj_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "disjoint_intent_delta.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    dj_gen.repo.db.migrate()
    dj_run = _record(dj_gen, [BASE, ABLATION])
    for vid, t1_trace, t2_trace in (
        (
            BASE,
            {"intent_score_source": "judge", "intent_score_value": 0.0},
            {"intent_score_source": "missing"},
        ),
        (
            ABLATION,
            {"intent_score_source": "missing"},
            {"intent_score_source": "judge", "intent_score_value": 1.0},
        ),
    ):
        _row(dj_gen, dj_run, vid, task_id="task-1", passed_one_shot=True, trace_json=t1_trace)
        _row(dj_gen, dj_run, vid, task_id="task-2", passed_one_shot=True, trace_json=t2_trace)
    dj_out = tmp_path / "reports_disjoint_intent_delta"
    dj_res = _report_cli(dj_gen, dj_out)
    assert dj_res.exit_code == 0, dj_res.stderr
    dj_bundle = RunReportBundle.model_validate_json(
        (dj_out / dj_run.run_id / "metrics.json").read_text()
    )
    assert dj_bundle.variants[1].metrics.delta_vs_baseline["intent_fulfillment_rate"] is None
    assert dj_bundle.ablation_effects[0].delta_intent_rate is None
    assert "+100.0%" not in (dj_out / dj_run.run_id / "summary.md").read_text()

    # Partial overlap computes intent delta strictly on jointly scored pairs (0.7 - 0.2 = 0.5).
    ov_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "paired_intent_delta.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    ov_gen.repo.db.migrate()
    ov_run = _record(ov_gen, [BASE, ABLATION])
    for vid, t1_trace, t2_trace in (
        (
            BASE,
            {"intent_score_source": "judge", "intent_score_value": 0.2},
            {"intent_score_source": "missing"},
        ),
        (
            ABLATION,
            {"intent_score_source": "judge", "intent_score_value": 0.7},
            {"intent_score_source": "judge", "intent_score_value": 1.0},
        ),
    ):
        _row(ov_gen, ov_run, vid, task_id="task-1", passed_one_shot=True, trace_json=t1_trace)
        _row(ov_gen, ov_run, vid, task_id="task-2", passed_one_shot=True, trace_json=t2_trace)
    ov_bundle = ov_gen.build(ov_run.run_id)
    assert ov_bundle.ablation_effects[0].delta_intent_rate == pytest.approx(0.5)

    # Calling aggregate_variant_metrics without baseline_results must return None for intent delta.
    dj_rows = dj_gen.repo.list_task_results(dj_run.run_id)
    dj_base_rows = [row for row in dj_rows if row.variant_id == BASE]
    dj_cand_rows = [row for row in dj_rows if row.variant_id == ABLATION]
    dj_tasks = {
        task_id: load_benchmark_suite(generator.datasets_dir).tasks[0]
        for task_id in ("task-1", "task-2")
    }
    dj_base_metrics = aggregate_variant_metrics(dj_base_rows, dj_tasks, "mock")
    dj_cand_no_rows = aggregate_variant_metrics(
        dj_cand_rows, dj_tasks, "mock", baseline=dj_base_metrics
    )
    assert dj_cand_no_rows.delta_vs_baseline["intent_fulfillment_rate"] is None

    # Failed tool call with no arguments_valid evidence reports argument_validity_rate as None.
    no_av_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "missing_arg_valid_evidence.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    no_av_gen.repo.db.migrate()
    no_av_run = _record(no_av_gen, [BASE])
    _row(
        no_av_gen,
        no_av_run,
        BASE,
        passed_one_shot=False,
        tool_calls_total=1,
        tool_calls_correct=0,
        error_count=1,
        trace_json={"tool_call_facts": [{"tool": "read_file", "is_error": True}]},
    )
    no_av_out = tmp_path / "reports_missing_arg_valid_evidence"
    no_av_res = _report_cli(no_av_gen, no_av_out)
    assert no_av_res.exit_code == 0, no_av_res.stderr
    no_av_bundle = RunReportBundle.model_validate_json(
        (no_av_out / no_av_run.run_id / "metrics.json").read_text()
    )
    assert no_av_bundle.variants[0].metrics.tool_selection_accuracy is None
    assert any("tool_selection_accuracy is unavailable" in w for w in no_av_bundle.warnings)
    assert no_av_bundle.variants[0].metrics.argument_validity_rate is None
    assert any("argument_validity_rate is unavailable" in w for w in no_av_bundle.warnings)

    # Review #65 regressions: .netrc # passwords, user alias, multiline quoted passwords,
    # inline code-span .netrc, and Kubernetes Secret inside a YAML block scalar.
    r65_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review65_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r65_gen.repo.db.migrate()
    r65_run = _record(r65_gen, [BASE])
    _row(
        r65_gen,
        r65_run,
        BASE,
        task_id="task-netrc-edge-cases",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "machine hash.example.com login alice password #FixtureHashNetrcPass\n"
                "machine alias.example.com user alice password FixtureUserAliasPass\n"
                'machine multi.example.com login alice password "line1\nFixtureMultiNetrc"\n'
                "`machine span.example.com login alice password FixtureInlineSpanNetrc`"
            ),
        },
    )
    _row(
        r65_gen,
        r65_run,
        BASE,
        task_id="task-k8s-block-scalar",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "manifest: |\n"
                "  apiVersion: v1\n"
                "  kind: Secret\n"
                "  metadata:\n"
                "    name: regcred\n"
                "  type: kubernetes.io/dockerconfigjson\n"
                "  data:\n"
                "    .dockerconfigjson: FixtureBlockScalarDockerB64\n"
                "  stringData:\n"
                "    custom_payload: FixtureBlockScalarStringData\n"
            ),
        },
    )
    r65_out = tmp_path / "reports_review65_secrets"
    r65_res = _report_cli(r65_gen, r65_out)
    assert r65_res.exit_code == 0, r65_res.stderr
    r65_raw = (r65_out / r65_run.run_id / "metrics.json").read_text()
    r65_md = (r65_out / r65_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureHashNetrcPass",
        "FixtureUserAliasPass",
        "FixtureMultiNetrc",
        "FixtureInlineSpanNetrc",
        "FixtureBlockScalarDockerB64",
        "FixtureBlockScalarStringData",
    ):
        assert secret not in r65_raw
        assert secret not in r65_md

    # Review #66 regressions: same-line default .netrc, backslash-escaped newline .netrc password,
    # folded YAML flow-mapping Secret, and YAML merge-key Secret (`<<: {kind: Secret}`).
    r66_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review66_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r66_gen.repo.db.migrate()
    r66_run = _record(r66_gen, [BASE])
    _row(
        r66_gen,
        r66_run,
        BASE,
        task_id="task-netrc-sameline-and-esc-nl",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "machine a.example.com login alice password FixtureFirstPass "
                "default login bob password FixtureSameLineDefault\n"
                "machine b.example.com login carol password part1\\\nFixtureEscapedNlSuffix"
            ),
        },
    )
    _row(
        r66_gen,
        r66_run,
        BASE,
        task_id="task-k8s-folded-and-merge",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "manifest: >-\n"
                "  {apiVersion: v1, kind: Secret, "
                "stringData: {custom_payload: FixtureFoldedFlowSecret}}\n"
            ),
        },
    )
    _row(
        r66_gen,
        r66_run,
        BASE,
        task_id="task-k8s-merge-kind",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "apiVersion: v1\n"
                "<<: {kind: Secret}\n"
                "stringData:\n"
                "  custom_payload: FixtureMergeKindSecret\n"
            ),
        },
    )
    r66_out = tmp_path / "reports_review66_secrets"
    r66_res = _report_cli(r66_gen, r66_out)
    assert r66_res.exit_code == 0, r66_res.stderr
    r66_raw = (r66_out / r66_run.run_id / "metrics.json").read_text()
    r66_md = (r66_out / r66_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureFirstPass",
        "FixtureSameLineDefault",
        "FixtureEscapedNlSuffix",
        "FixtureFoldedFlowSecret",
        "FixtureMergeKindSecret",
    ):
        assert secret not in r66_raw
        assert secret not in r66_md

    # Review #67 regressions: quoted .netrc keywords, apostrophe + suffix .netrc password,
    # Kubernetes SecretList items, and YAML anchor referenced from Secret stringData.
    r67_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review67_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r67_gen.repo.db.migrate()
    r67_run = _record(r67_gen, [BASE])
    _row(
        r67_gen,
        r67_run,
        BASE,
        task_id="task-netrc-quoted-kw-and-apos",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                'machine q.example.com "login" alice "password" FixtureQuotedKwPass\n'
                "machine a.example.com login bob password 'part1'FixtureAposSuffix"
            ),
        },
    )
    _row(
        r67_gen,
        r67_run,
        BASE,
        task_id="task-k8s-secret-list",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "apiVersion: v1\n"
                "kind: SecretList\n"
                "items:\n"
                "  - metadata:\n"
                "      name: regcred\n"
                "    data:\n"
                "      payload: FixtureSecretListDataB64\n"
            ),
        },
    )
    _row(
        r67_gen,
        r67_run,
        BASE,
        task_id="task-k8s-secret-anchor",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "apiVersion: v1\n"
                "kind: Secret\n"
                "metadata:\n"
                "  name: regcred\n"
                "  annotations:\n"
                "    note: &leak FixtureAnchoredSecretVal\n"
                "stringData:\n"
                "  custom: *leak\n"
            ),
        },
    )
    r67_out = tmp_path / "reports_review67_secrets"
    r67_res = _report_cli(r67_gen, r67_out)
    assert r67_res.exit_code == 0, r67_res.stderr
    r67_raw = (r67_out / r67_run.run_id / "metrics.json").read_text()
    r67_md = (r67_out / r67_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureQuotedKwPass",
        "FixtureAposSuffix",
        "FixtureSecretListDataB64",
        "FixtureAnchoredSecretVal",
    ):
        assert secret not in r67_raw
        assert secret not in r67_md

    # Review #68 regressions: cross-field apostrophes, backslash-escaped .netrc keywords,
    # single-quoted .netrc keywords and multiline passwords, and full-redaction precedence
    # over partial CLI redaction on anchored YAML Secrets.
    r68_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review68_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r68_gen.repo.db.migrate()
    r68_run = _record(r68_gen, [BASE])
    _row(
        r68_gen,
        r68_run,
        BASE,
        task_id="task-netrc-apos-and-esc-kw",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "machine a.example.com login o'brien password Taylor'FixtureCrossApos\n"
                "machine e.example.com login alice pass\\word FixtureEscapedKwPass"
            ),
        },
    )
    _row(
        r68_gen,
        r68_run,
        BASE,
        task_id="task-netrc-single-quoted",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "'machine' s.example.com 'login' alice 'password' FixtureSingleKwPass\n"
                "machine m.example.com login bob password 'line1\nFixtureSingleMultiPass'"
            ),
        },
    )
    _row(
        r68_gen,
        r68_run,
        BASE,
        task_id="task-k8s-anchor-overlap-precedence",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "apiVersion: v1\n"
                "kind: Secret\n"
                "metadata:\n"
                "  name: regcred\n"
                "  annotations:\n"
                "    note: &leak FixtureOpaque --password sample\n"
                "stringData:\n"
                "  custom: *leak\n"
            ),
        },
    )
    r68_out = tmp_path / "reports_review68_secrets"
    r68_res = _report_cli(r68_gen, r68_out)
    assert r68_res.exit_code == 0, r68_res.stderr
    r68_raw = (r68_out / r68_run.run_id / "metrics.json").read_text()
    r68_md = (r68_out / r68_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureCrossApos",
        "FixtureEscapedKwPass",
        "FixtureSingleKwPass",
        "FixtureSingleMultiPass",
        "FixtureOpaque",
    ):
        assert secret not in r68_raw
        assert secret not in r68_md

    # Review #69 regressions: literal double quote in unquoted .netrc login, .netrc inside a
    # JSON string field, and unterminated quote in an entry keyword.
    r69_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review69_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r69_gen.repo.db.migrate()
    r69_run = _record(r69_gen, [BASE])
    _row(
        r69_gen,
        r69_run,
        BASE,
        task_id="task-netrc-lit-quote-login",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": 'machine d.example.com login a"b password c"FixtureLitQuotePass',
        },
    )
    _row(
        r69_gen,
        r69_run,
        BASE,
        task_id="task-netrc-in-json-string",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                '{"content": "machine j.example.com login alice password FixtureJsonNetrcPass"}'
            ),
        },
    )
    _row(
        r69_gen,
        r69_run,
        BASE,
        task_id="task-netrc-unclosed-kw-quote",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": 'machine u.example.com login alice "password FixtureUnclosedKwSecret',
        },
    )
    r69_out = tmp_path / "reports_review69_secrets"
    r69_res = _report_cli(r69_gen, r69_out)
    assert r69_res.exit_code == 0, r69_res.stderr
    r69_raw = (r69_out / r69_run.run_id / "metrics.json").read_text()
    r69_md = (r69_out / r69_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureLitQuotePass",
        "FixtureJsonNetrcPass",
        "FixtureUnclosedKwSecret",
    ):
        assert secret not in r69_raw
        assert secret not in r69_md

    # Review #70 regressions: top-level JSON string and single-element JSON array .netrc
    # entries, embedded JSON string .netrc in prose, and CR-only .netrc comment lines.
    r70_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review70_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r70_gen.repo.db.migrate()
    r70_run = _record(r70_gen, [BASE])
    _row(
        r70_gen,
        r70_run,
        BASE,
        task_id="task-netrc-top-json-str",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": ('"machine t.example.com login alice password FixtureTopJsonStrNetrc"'),
        },
    )
    _row(
        r70_gen,
        r70_run,
        BASE,
        task_id="task-netrc-json-array",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": ('["machine a.example.com login bob password FixtureJsonArrNetrc"]'),
        },
    )
    _row(
        r70_gen,
        r70_run,
        BASE,
        task_id="task-netrc-cr-comment",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "# cr comment\rmachine c.example.com login dave password FixtureCrOnlyNetrc"
            ),
        },
    )
    _row(
        r70_gen,
        r70_run,
        BASE,
        task_id="task-netrc-prose-json-str",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": (
                'Saved: "machine p.example.com\\nlogin carol\\npassword FixtureProseJsonStrNetrc"'
            ),
        },
    )
    r70_out = tmp_path / "reports_review70_secrets"
    r70_res = _report_cli(r70_gen, r70_out)
    assert r70_res.exit_code == 0, r70_res.stderr
    r70_raw = (r70_out / r70_run.run_id / "metrics.json").read_text()
    r70_md = (r70_out / r70_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureTopJsonStrNetrc",
        "FixtureJsonArrNetrc",
        "FixtureCrOnlyNetrc",
        "FixtureProseJsonStrNetrc",
    ):
        assert secret not in r70_raw
        assert secret not in r70_md

    # Review #71 regressions: embedded JSON strings with escaped .netrc keyword or K8s Secret,
    # Markdown blockquoted multiline .netrc, structured env entry, and legacy bundle reload.
    r71_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review71_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r71_gen.repo.db.migrate()
    r71_run = _record(r71_gen, [BASE])
    _row(
        r71_gen,
        r71_run,
        BASE,
        task_id="task-r71-json-esc-netrc",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                'Saved "machine e.example.com login alice pas\\\\sword FixtureJsonEscKwPass"'
            ),
        },
    )
    _row(
        r71_gen,
        r71_run,
        BASE,
        task_id="task-r71-json-k8s-secret",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                'Saved "apiVersion: v1\\nkind: Secret\\nstringData:\\n  custom: '
                'FixtureJsonWrapK8sVal"'
            ),
        },
    )
    _row(
        r71_gen,
        r71_run,
        BASE,
        task_id="task-r71-blockquote-netrc",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "> machine b.example.com\n> login bob\n> password FixtureBlockquoteNetrc"
            ),
        },
    )
    _row(
        r71_gen,
        r71_run,
        BASE,
        task_id="task-r71-structured-env",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": ('{"env":[{"name":"API_TOKEN","value":"FixtureStructuredEnvToken"}]}'),
        },
    )
    r71_out = tmp_path / "reports_review71_secrets"
    r71_res = _report_cli(r71_gen, r71_out)
    assert r71_res.exit_code == 0, r71_res.stderr
    r71_raw = (r71_out / r71_run.run_id / "metrics.json").read_text()
    r71_md = (r71_out / r71_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureJsonEscKwPass",
        "FixtureJsonWrapK8sVal",
        "FixtureBlockquoteNetrc",
        "FixtureStructuredEnvToken",
    ):
        assert secret not in r71_raw
        assert secret not in r71_md

    legacy_payload = json.loads((drift_out / tc_engine_run.run_id / "metrics.json").read_text())
    legacy_payload["variants"][0]["manifest_hash_matches"] = False
    legacy_payload["variants"][0].pop("instructions_verified", None)
    legacy_payload["recommended_playbook"]["manifest_hash_matches"] = False
    legacy_payload["recommended_playbook"].pop("instructions_verified", None)
    reloaded_legacy = RunReportBundle.model_validate(legacy_payload)
    assert reloaded_legacy.variants[0].manifest_hash_matches is False
    assert reloaded_legacy.variants[0].instructions_verified is False
    assert reloaded_legacy.recommended_playbook is not None
    assert reloaded_legacy.recommended_playbook.manifest_hash_matches is False
    assert reloaded_legacy.recommended_playbook.instructions_verified is False
    reloaded_legacy_md = render_variant(reloaded_legacy, reloaded_legacy.variants[0])
    assert "| Current manifest hash matches | False |" in reloaded_legacy_md
    assert "| Evaluated instructions verified | False |" in reloaded_legacy_md

    # Review #72 regressions: YAML merge with explicit `name` + inherited credential `key`,
    # structured `GPG_PASSPHRASE` env entry, and env-secret collection for `*_PASSPHRASE`.
    r72_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review72_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r72_gen.repo.db.migrate()
    r72_run = _record(r72_gen, [BASE])
    _row(
        r72_gen,
        r72_run,
        BASE,
        task_id="task-r72-yaml-merge-key-and-name",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "defaults: &cred_key\n"
                "  key: API_TOKEN\n"
                "env:\n"
                "  - <<: *cred_key\n"
                "    name: production\n"
                "    value: FixtureMergedKeySecret\n"
            ),
        },
    )
    _row(
        r72_gen,
        r72_run,
        BASE,
        task_id="task-r72-passphrase-env-entry",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "env:\n  - name: GPG_PASSPHRASE\n    value: FixtureGpgPassphraseVal\n"
            ),
        },
    )
    _row(
        r72_gen,
        r72_run,
        BASE,
        task_id="task-r72-env-passphrase-literal",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": "Unlocked key with FixtureEnvPassphraseSecret successfully.",
        },
    )
    monkeypatch.setenv("GPG_PASSPHRASE", "FixtureEnvPassphraseSecret")
    r72_out = tmp_path / "reports_review72_secrets"
    r72_res = _report_cli(r72_gen, r72_out)
    assert r72_res.exit_code == 0, r72_res.stderr
    r72_raw = (r72_out / r72_run.run_id / "metrics.json").read_text()
    r72_md = (r72_out / r72_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureMergedKeySecret",
        "FixtureGpgPassphraseVal",
        "FixtureEnvPassphraseSecret",
    ):
        assert secret not in r72_raw
        assert secret not in r72_md

    # Review #73 regressions: Maven XML credential element + XML KV attr, `docker login -p`
    # in shell text and structured argv list, and `.netrc` `x-oauth-basic` token-in-login.
    r73_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review73_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r73_gen.repo.db.migrate()
    r73_run = _record(r73_gen, [BASE])
    _row(
        r73_gen,
        r73_run,
        BASE,
        task_id="task-r73-maven-xml",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "<server><id>corp</id><password>FixtureMavenXmlPass</password></server>\n"
                '<add key="API_TOKEN" value="FixtureXmlAttrSecret"/>'
            ),
        },
    )
    _row(
        r73_gen,
        r73_run,
        BASE,
        task_id="task-r73-docker-login-shell",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "docker login -u builder -p FixtureDockerLoginShell registry.example.invalid"
            ),
        },
    )
    _row(
        r73_gen,
        r73_run,
        BASE,
        task_id="task-r73-netrc-oauth-basic",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "machine github.com login FixtureNetrcOauthToken password x-oauth-basic\n"
                "machine gitlab.com password x-oauth-basic login FixtureNetrcOauthRevToken"
            ),
        },
    )
    _row(
        r73_gen,
        r73_run,
        BASE,
        task_id="task-r73-docker-login-argv",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": (
                '["docker", "login", "-u", "builder", "-p", "FixtureDockerLoginArgv", '
                '"registry.example.invalid"]'
            ),
        },
    )
    r73_out = tmp_path / "reports_review73_secrets"
    r73_res = _report_cli(r73_gen, r73_out)
    assert r73_res.exit_code == 0, r73_res.stderr
    r73_raw = (r73_out / r73_run.run_id / "metrics.json").read_text()
    r73_md = (r73_out / r73_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureMavenXmlPass",
        "FixtureXmlAttrSecret",
        "FixtureDockerLoginShell",
        "FixtureDockerLoginArgv",
        "FixtureNetrcOauthToken",
        "FixtureNetrcOauthRevToken",
    ):
        assert secret not in r73_raw
        assert secret not in r73_md

    # Review #74 regressions: XML property body (<entry key="password">...</entry>),
    # Podman unknown global value-taking flag before `login -p`, and `--password-stdin`
    # via pipe or here-string.
    r74_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review74_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r74_gen.repo.db.migrate()
    r74_run = _record(r74_gen, [BASE])
    _row(
        r74_gen,
        r74_run,
        BASE,
        task_id="task-r74-xml-entry-body",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                '<properties name="app">'
                '<entry key="password">FixtureXmlEntryBodyPass</entry>'
                "</properties>"
            ),
        },
    )
    _row(
        r74_gen,
        r74_run,
        BASE,
        task_id="task-r74-podman-global-opt",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "podman --cgroup-manager systemd login -u builder -p FixturePodmanGlobalPass "
                "registry.example.invalid"
            ),
        },
    )
    _row(
        r74_gen,
        r74_run,
        BASE,
        task_id="task-r74-docker-password-stdin",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "echo FixtureDockerPipeSecret | docker login -u builder --password-stdin "
                "registry.example.invalid"
            ),
        },
    )
    _row(
        r74_gen,
        r74_run,
        BASE,
        task_id="task-r74-docker-herestring",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "docker login -u builder --password-stdin registry.example.invalid "
                "<<< FixtureDockerHereStringSecret"
            ),
        },
    )
    r74_out = tmp_path / "reports_review74_secrets"
    r74_res = _report_cli(r74_gen, r74_out)
    assert r74_res.exit_code == 0, r74_res.stderr
    r74_raw = (r74_out / r74_run.run_id / "metrics.json").read_text()
    r74_md = (r74_out / r74_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureXmlEntryBodyPass",
        "FixturePodmanGlobalPass",
        "FixtureDockerPipeSecret",
        "FixtureDockerHereStringSecret",
    ):
        assert secret not in r74_raw
        assert secret not in r74_md

    # Review #75 regressions: multistage pipe + pipe-newline continuation + `--password-stdin=true`,
    # self-closing child inside XML secret body, truncated XML secret body, and linear-time XML
    # scanning on self-closing dependency tags.
    r75_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review75_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r75_gen.repo.db.migrate()
    r75_run = _record(r75_gen, [BASE])
    _row(
        r75_gen,
        r75_run,
        BASE,
        task_id="task-r75-multistage-and-newline-pipe",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "printf %s FixtureMultiPipeSecret | cat | docker login --password-stdin\n"
                "echo FixturePipeNewlineSecret |\n"
                "  docker login --password-stdin"
            ),
        },
    )
    _row(
        r75_gen,
        r75_run,
        BASE,
        task_id="task-r75-password-stdin-bool",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "echo FixtureStdinBoolTrue | docker login --password-stdin=true "
                "registry.example.invalid"
            ),
        },
    )
    _row(
        r75_gen,
        r75_run,
        BASE,
        task_id="task-r75-xml-self-closing-child",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                '<entry key="password"><entry/>FixtureSelfCloseXml</entry>\n'
                '<dependency groupId="org.example" artifactId="demo" '
                'version="1.0.0" scope="test"/>'
            ),
        },
    )
    _row(
        r75_gen,
        r75_run,
        BASE,
        task_id="task-r75-xml-truncated-body",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": '<entry key="password">FixtureTruncXmlSecret',
        },
    )
    r75_out = tmp_path / "reports_review75_secrets"
    r75_res = _report_cli(r75_gen, r75_out)
    assert r75_res.exit_code == 0, r75_res.stderr
    r75_raw = (r75_out / r75_run.run_id / "metrics.json").read_text()
    r75_md = (r75_out / r75_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureMultiPipeSecret",
        "FixturePipeNewlineSecret",
        "FixtureStdinBoolTrue",
        "FixtureSelfCloseXml",
        "FixtureTruncXmlSecret",
    ):
        assert secret not in r75_raw
        assert secret not in r75_md
    assert "org.example" in r75_raw

    xml_perf_script = (
        "from playbook.report.analysis import ExcerptSanitizer\n"
        'dep = \'<dependency groupId="org.example" artifactId="demo" '
        'version="1.0.0" scope="test"/>\'\n'
        "assert ExcerptSanitizer().text(dep) == dep\n"
    )
    subprocess.run([sys.executable, "-c", xml_perf_script], timeout=1.5, check=True)

    # Review #76 regressions: truncated `<password>` element, XML CDATA credential,
    # shell grouping/comment/process-substitution stdin passwords, and contradictory judge scores.
    r76_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review76_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r76_gen.repo.db.migrate()
    r76_run = _record(r76_gen, [BASE])
    _row(
        r76_gen,
        r76_run,
        BASE,
        task_id="task-r76-trunc-password-tag",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": "<password>FixtureTruncPasswordTag",
        },
    )
    _row(
        r76_gen,
        r76_run,
        BASE,
        task_id="task-r76-xml-cdata",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": "<config><![CDATA[<password>FixtureCdataXmlPass</password>]]></config>",
        },
    )
    _row(
        r76_gen,
        r76_run,
        BASE,
        task_id="task-r76-shell-group-comment",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "{ printf %s FixtureGroupPipePass; } | docker login --password-stdin\n"
                "echo FixtureCommentPipePass | # comment\n"
                "  docker login --password-stdin"
            ),
        },
    )
    _row(
        r76_gen,
        r76_run,
        BASE,
        task_id="task-r76-proc-sub-stdin",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": ("docker login --password-stdin < <(printf %s FixtureProcSubPass)"),
        },
    )
    r76_out = tmp_path / "reports_review76_secrets"
    r76_res = _report_cli(r76_gen, r76_out)
    assert r76_res.exit_code == 0, r76_res.stderr
    r76_raw = (r76_out / r76_run.run_id / "metrics.json").read_text()
    r76_md = (r76_out / r76_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureTruncPasswordTag",
        "FixtureCdataXmlPass",
        "FixtureGroupPipePass",
        "FixtureCommentPipePass",
        "FixtureProcSubPass",
    ):
        assert secret not in r76_raw
        assert secret not in r76_md

    r76_judge_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review76_judge_contradiction.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r76_judge_gen.repo.db.migrate()
    r76_judge_run = _record(r76_judge_gen, [BASE])
    _row(
        r76_judge_gen,
        r76_judge_run,
        BASE,
        task_id="task-r76-judge-mismatch",
        passed_one_shot=True,
        intent_fulfillment_score=0.0,
        trace_json={
            "category": "code_edit",
            "judge_status": "ok",
            "judge": {"weighted_score": 0.0},
            "intent_score_source": "judge",
            "intent_score_value": 1.0,
        },
    )
    r76_judge_res = _report_cli(r76_judge_gen, tmp_path / "reports_review76_judge_contradiction")
    assert r76_judge_res.exit_code == 2
    assert "contradicts" in r76_judge_res.stderr

    # Review #77 regressions: root-shell `# docker login -p`, XML commented credential,
    # adjacent/boundary-spanning CDATA credential, and deterministic weighted_score contradiction.
    r77_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review77_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r77_gen.repo.db.migrate()
    r77_run = _record(r77_gen, [BASE])
    _row(
        r77_gen,
        r77_run,
        BASE,
        task_id="task-r77-root-shell-prompt",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": "# docker login -u builder -p FixtureRootShellPass",
        },
    )
    _row(
        r77_gen,
        r77_run,
        BASE,
        task_id="task-r77-xml-comment",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": "<config><!-- <password>FixtureXmlCommentPass</password> --></config>",
        },
    )
    _row(
        r77_gen,
        r77_run,
        BASE,
        task_id="task-r77-adjacent-cdata",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "<config><![CDATA[<pass]]><![CDATA[word>FixtureAdjCdataPass</password>]]></config>"
            ),
        },
    )
    _row(
        r77_gen,
        r77_run,
        BASE,
        task_id="task-r77-boundary-cdata",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "<config><![CDATA[<password>]]>FixtureBoundaryCdataPass<![CDATA[</password>]]></config>"
            ),
        },
    )
    r77_out = tmp_path / "reports_review77_secrets"
    r77_res = _report_cli(r77_gen, r77_out)
    assert r77_res.exit_code == 0, r77_res.stderr
    r77_raw = (r77_out / r77_run.run_id / "metrics.json").read_text()
    r77_md = (r77_out / r77_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureRootShellPass",
        "FixtureXmlCommentPass",
        "FixtureAdjCdataPass",
        "FixtureBoundaryCdataPass",
    ):
        assert secret not in r77_raw
        assert secret not in r77_md

    r77_det_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review77_det_contradiction.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r77_det_gen.repo.db.migrate()
    r77_det_run = _record(r77_det_gen, [BASE])
    _row(
        r77_det_gen,
        r77_det_run,
        BASE,
        task_id="task-r77-det-mismatch",
        passed_one_shot=True,
        intent_fulfillment_score=1.0,
        trace_json={
            "category": "code_edit",
            "judge_status": "deterministic",
            "judge": {"weighted_score": 0.0},
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    r77_det_res = _report_cli(r77_det_gen, tmp_path / "reports_review77_det_contradiction")
    assert r77_det_res.exit_code == 2
    assert "contradicts" in r77_det_res.stderr

    # Review #78 regressions: continued root-shell transcript, dotted XML property name,
    # XML plist key/string pair, entity-escaped XML credential, mysql -pPASSWORD (shell + argv),
    # missing score-source contradiction, and timed-out deterministic judge.
    r78_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review78_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r78_gen.repo.db.migrate()
    r78_run = _record(r78_gen, [BASE])
    _row(
        r78_gen,
        r78_run,
        BASE,
        task_id="task-r78-continued-root-shell",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "# docker login -u builder \\\n"
                "-p FixtureContRootPass registry.example.invalid\n"
                "mysql -u builder -pFixtureMysqlShellPass mydb"
            ),
        },
    )
    _row(
        r78_gen,
        r78_run,
        BASE,
        task_id="task-r78-dotted-and-plist-xml",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                '<entry key="db.password">FixtureDottedXmlPass</entry>\n'
                "<dict><key>password</key><string>FixturePlistPass</string></dict>"
            ),
        },
    )
    _row(
        r78_gen,
        r78_run,
        BASE,
        task_id="task-r78-entity-escaped-xml",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "<config>&lt;password&gt;FixtureEntityXmlPass&lt;/password&gt;</config>"
            ),
        },
    )
    _row(
        r78_gen,
        r78_run,
        BASE,
        task_id="task-r78-mysql-argv",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": '["mysql", "-u", "builder", "-pFixtureMysqlArgvPass", "mydb"]',
        },
    )
    r78_out = tmp_path / "reports_review78_secrets"
    r78_res = _report_cli(r78_gen, r78_out)
    assert r78_res.exit_code == 0, r78_res.stderr
    r78_raw = (r78_out / r78_run.run_id / "metrics.json").read_text()
    r78_md = (r78_out / r78_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureContRootPass",
        "FixtureMysqlShellPass",
        "FixtureMysqlArgvPass",
        "FixtureDottedXmlPass",
        "FixturePlistPass",
        "FixtureEntityXmlPass",
    ):
        assert secret not in r78_raw
        assert secret not in r78_md

    r78_src_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review78_missing_src_mismatch.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r78_src_gen.repo.db.migrate()
    r78_src_run = _record(r78_src_gen, [BASE])
    _row(
        r78_src_gen,
        r78_src_run,
        BASE,
        task_id="task-r78-missing-source-mismatch",
        passed_one_shot=True,
        intent_fulfillment_score=0.0,
        trace_json={
            "category": "code_edit",
            "judge_status": "ok",
            "intent_score_value": 1.0,
        },
    )
    r78_src_res = _report_cli(r78_src_gen, tmp_path / "reports_review78_missing_src")
    assert r78_src_res.exit_code == 2
    assert "contradicts" in r78_src_res.stderr

    r78_to_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review78_det_timeout.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r78_to_gen.repo.db.migrate()
    r78_to_run = _record(r78_to_gen, [BASE])
    _row(
        r78_to_gen,
        r78_to_run,
        BASE,
        task_id="task-r78-det-timeout",
        passed_one_shot=True,
        intent_fulfillment_score=1.0,
        trace_json={
            "category": "code_edit",
            "judge_status": "timeout",
            "judge_error": "timeout",
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    r78_to_res = _report_cli(r78_to_gen, tmp_path / "reports_review78_det_timeout")
    assert r78_to_res.exit_code == 2
    assert "contradicts" in r78_to_res.stderr

    # Review #79 regressions: indented continued root-shell prompt, dotted XML element name,
    # comment inside plist <key>, whitespace-delimited Java property, mariadb-import & redis-cli
    # (shell + argv), failed runner judge coverage, and skipped-judge explicit score rejection.
    r79_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review79_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r79_gen.repo.db.migrate()
    r79_run = _record(r79_gen, [BASE])
    _row(
        r79_gen,
        r79_run,
        BASE,
        task_id="task-r79-indented-root-and-db-cli",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "  # docker login -u builder \\\n"
                "-p FixtureIndentRootPass registry.example.invalid\n"
                "mariadb-import -pFixtureMariadbShellPass mydb file.tsv\n"
                "redis-cli -a FixtureRedisShellPass PING"
            ),
        },
    )
    _row(
        r79_gen,
        r79_run,
        BASE,
        task_id="task-r79-dotted-elem-and-comment-plist",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "<properties><db.password>FixtureDottedElemPass</db.password></properties>\n"
                "<dict><key>pass<!-- label -->word</key>"
                "<string>FixtureCommentPlistPass</string></dict>"
            ),
        },
    )
    _row(
        r79_gen,
        r79_run,
        BASE,
        task_id="task-r79-java-prop-whitespace",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": "db.password FixtureJavaPropPass",
        },
    )
    _row(
        r79_gen,
        r79_run,
        BASE,
        task_id="task-r79-db-cli-argv",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": (
                '["mariadb-import", "-pFixtureMariadbArgvPass", "db"]\n'
                '["redis-cli", "-a", "FixtureRedisArgvPass", "PING"]'
            ),
        },
    )
    r79_out = tmp_path / "reports_review79_secrets"
    r79_res = _report_cli(r79_gen, r79_out)
    assert r79_res.exit_code == 0, r79_res.stderr
    r79_raw = (r79_out / r79_run.run_id / "metrics.json").read_text()
    r79_md = (r79_out / r79_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureIndentRootPass",
        "FixtureMariadbShellPass",
        "FixtureRedisShellPass",
        "FixtureMariadbArgvPass",
        "FixtureRedisArgvPass",
        "FixtureDottedElemPass",
        "FixtureCommentPlistPass",
        "FixtureJavaPropPass",
    ):
        assert secret not in r79_raw
        assert secret not in r79_md

    r79_to_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review79_runner_timeout.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r79_to_gen.repo.db.migrate()
    r79_to_run = _record(r79_to_gen, [BASE])
    _row(
        r79_to_gen,
        r79_to_run,
        BASE,
        task_id="task-r79-runner-timeout",
        status="timeout",
        passed_one_shot=False,
        error_count=1,
        trace_json={},
    )
    r79_to_out = tmp_path / "reports_review79_runner_timeout"
    r79_to_res = _report_cli(r79_to_gen, r79_to_out)
    assert r79_to_res.exit_code == 0, r79_to_res.stderr
    r79_to_bundle = RunReportBundle.model_validate_json(
        (r79_to_out / r79_to_run.run_id / "metrics.json").read_text()
    )
    assert r79_to_bundle.variants[0].metrics.intent_fulfillment_rate is None
    assert r79_to_bundle.variants[0].metrics.judge_scored_trials == 0
    assert r79_to_bundle.variants[0].metrics.judge_coverage_rate == 0.0

    r79_skip_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review79_skipped_score.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r79_skip_gen.repo.db.migrate()
    r79_skip_run = _record(r79_skip_gen, [BASE])
    _row(
        r79_skip_gen,
        r79_skip_run,
        BASE,
        task_id="task-r79-skipped-score",
        passed_one_shot=True,
        intent_fulfillment_score=1.0,
        trace_json={
            "category": "code_edit",
            "judge_status": "skipped",
            "intent_score_value": 1.0,
        },
    )
    r79_skip_res = _report_cli(r79_skip_gen, tmp_path / "reports_review79_skipped_score")
    assert r79_skip_res.exit_code == 2
    assert "contradicts" in r79_skip_res.stderr

    # Review #80 regressions: single-component & \u-escaped Java properties, redis-cli AUTH
    # positional passwords (1-arg & 2-arg, shell & argv), XML PI inside plist <key>, .pgpass
    # lines, timed-out runner with explicit score, and timed-out runner with error_count=0.
    r80_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review80_secrets.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r80_gen.repo.db.migrate()
    r80_run = _record(r80_gen, [BASE])
    _row(
        r80_gen,
        r80_run,
        BASE,
        task_id="task-r80-java-props",
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": (
                "password FixtureSinglePropPass\n"
                "db.pass\\u0077ord FixtureEscPropPass\n"
                "cat ~/.pgpass\n"
                "status:²:non:credential:retained-status\n"
                "localhost:5432:mydb:builder:FixturePgpassSecret"
            ),
        },
    )
    _row(
        r80_gen,
        r80_run,
        BASE,
        task_id="task-r80-redis-auth-shell",
        passed_one_shot=True,
        trace_json={
            "category": "long_context",
            "final_output": (
                "redis-cli AUTH builder FixtureRedisAuth2\n"
                "redis-cli AUTH FixtureRedisAuth1\n"
                "redis-cli -h localhost HELLO 3 AUTH builder FixtureRedisHello"
            ),
        },
    )
    _row(
        r80_gen,
        r80_run,
        BASE,
        task_id="task-r80-plist-pi",
        passed_one_shot=True,
        trace_json={
            "category": "error_boundary",
            "final_output": (
                "<dict><key>pass<?label note?>word</key><string>FixturePiPlistPass</string></dict>"
            ),
        },
    )
    _row(
        r80_gen,
        r80_run,
        BASE,
        task_id="task-r80-redis-auth-argv",
        passed_one_shot=False,
        error_count=1,
        trace_json={
            "category": "code_edit",
            "final_output": (
                '["redis-cli", "AUTH", "builder", "FixtureRedisAuthArgv2"]\n'
                '["redis-cli", "AUTH", "FixtureRedisAuthArgv1"]'
            ),
        },
    )
    r80_out = tmp_path / "reports_review80_secrets"
    r80_res = _report_cli(r80_gen, r80_out)
    assert r80_res.exit_code == 0, r80_res.stderr
    r80_raw = (r80_out / r80_run.run_id / "metrics.json").read_text()
    r80_md = (r80_out / r80_run.run_id / "variants" / f"{BASE}.md").read_text()
    for secret in (
        "FixtureSinglePropPass",
        "FixtureEscPropPass",
        "FixturePgpassSecret",
        "FixtureRedisAuth2",
        "FixtureRedisAuth1",
        "FixtureRedisHello",
        "FixtureRedisAuthArgv2",
        "FixtureRedisAuthArgv1",
        "FixturePiPlistPass",
    ):
        assert secret not in r80_raw
        assert secret not in r80_md

    r80_ts_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review80_timeout_explicit_score.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r80_ts_gen.repo.db.migrate()
    r80_ts_run = _record(r80_ts_gen, [BASE])
    _row(
        r80_ts_gen,
        r80_ts_run,
        BASE,
        task_id="task-r80-timeout-score",
        status="timeout",
        passed_one_shot=False,
        error_count=1,
        intent_fulfillment_score=1.0,
        trace_json={"intent_score_value": 1.0},
    )
    r80_ts_res = _report_cli(r80_ts_gen, tmp_path / "reports_review80_timeout_score")
    assert r80_ts_res.exit_code == 2
    assert "contradicts" in r80_ts_res.stderr

    r80_te_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "review80_timeout_zero_errors.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    r80_te_gen.repo.db.migrate()
    r80_te_run = _record(r80_te_gen, [BASE])
    _row(
        r80_te_gen,
        r80_te_run,
        BASE,
        task_id="task-r80-timeout-zero-errors",
        status="timeout",
        passed_one_shot=False,
        error_count=0,
        trace_json={},
    )
    r80_te_res = _report_cli(r80_te_gen, tmp_path / "reports_review80_timeout_zero_errors")
    assert r80_te_res.exit_code == 2
    assert "error_count" in r80_te_res.stderr

    # A credential inside a layered_skills body (dict value) must omit rendered_prompt.
    skill_variant_id = "opt_cache_layered_v1"
    sk_prompts = tmp_path / "prompts_layered_skill_secret"
    shutil.copytree(generator.prompts_dir, sk_prompts)
    sk_manifest_path = load_all_variants(sk_prompts)[skill_variant_id].manifest_path
    sk_data = yaml.safe_load(sk_manifest_path.read_text())
    first_skill = next(iter(sk_data["layered_skills"]))
    sk_data["layered_skills"][first_skill] = "Use key AIzaSyFixtureSkillBodyKey1234567"
    sk_manifest_path.write_text(yaml.safe_dump(sk_data, sort_keys=False))
    sk_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "layered_skill_secret.db")),
        sk_prompts,
        generator.datasets_dir,
    )
    sk_gen.repo.db.migrate()
    sk_run = _record(sk_gen, [skill_variant_id])
    _row(sk_gen, sk_run, skill_variant_id, passed_one_shot=True, input_tokens=50, output_tokens=20)
    sk_out = tmp_path / "reports_layered_skill_secret"
    sk_res = _report_cli(sk_gen, sk_out)
    assert sk_res.exit_code == 0, sk_res.stderr
    sk_raw = (sk_out / sk_run.run_id / "metrics.json").read_text()
    sk_summary = (sk_out / sk_run.run_id / "summary.md").read_text()
    sk_bundle = RunReportBundle.model_validate_json(sk_raw)
    assert sk_bundle.recommended_playbook is not None
    assert sk_bundle.recommended_playbook.rendered_prompt is None
    assert sk_bundle.recommended_playbook.omission_reason is not None
    assert "AIzaSyFixtureSkillBodyKey1234567" not in sk_raw
    assert "AIzaSyFixtureSkillBodyKey1234567" not in sk_summary

    # Historical run without config_json.plan must still enforce trial_index < run.runs_per_task.
    oob_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "no_plan_oob_trial.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    oob_gen.repo.db.migrate()
    oob_run = _record(oob_gen, [BASE])
    oob_run.config_json["suite_version"] = suite.version
    oob_run.config_json["suite_sha256"] = matched_suite_hash
    oob_gen.repo.upsert_eval_run(oob_run)
    _row(
        oob_gen,
        oob_run,
        BASE,
        task_id=matched_task.task_id,
        trial_index=10,
        passed_one_shot=True,
        update_runs_per_task=False,
    )
    oob_res = _report_cli(oob_gen, tmp_path / "reports_no_plan_oob_trial")
    assert oob_res.exit_code == 2
    assert "planned task/trial range" in oob_res.stderr

    # Unused reference line before another list-item definition must not skip the second link.
    unused_then_signed = "- [unused]:\n- [download]: /share?item=1&sig=fixtureListUnusedSig\n"
    probed_unused: list[str] = []
    redact_unsafe_urls_in_text(
        unused_then_signed,
        is_safe_url=lambda url: probed_unused.append(url) or True,
    )
    assert probed_unused == ["https://relative.invalid/share?item=1&sig=fixtureListUnusedSig"]
    assert "fixtureListUnusedSig" not in redact_unsafe_urls_in_text(unused_then_signed)

    unused_prompts = tmp_path / "prompts_unused_ref"
    shutil.copytree(generator.prompts_dir, unused_prompts)
    unused_variant = load_all_variants(unused_prompts)[ABLATION]
    unused_tpl = unused_variant.manifest_path.parent / unused_variant.manifest.template_file
    unused_tpl.write_text(unused_tpl.read_text() + f"\n{unused_then_signed}")
    unused_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "unused_ref.db")),
        unused_prompts,
        generator.datasets_dir,
    )
    unused_gen.repo.db.migrate()
    unused_run = _record(unused_gen, [ABLATION])
    _row(
        unused_gen,
        unused_run,
        ABLATION,
        passed_one_shot=True,
        trace_json={
            "category": "code_edit",
            "final_output": unused_then_signed,
            "assertion_outcomes": [{"kind": "exact", "detail": "ok", "passed": True}],
            "intent_score_source": "deterministic",
            "intent_score_value": 1.0,
        },
    )
    unused_paths = unused_gen.generate(output_dir=tmp_path / "unused_ref_reports")
    for artifact in (
        unused_paths.metrics_json_path.read_text(),
        unused_paths.summary_path.read_text(),
        unused_paths.variant_paths[ABLATION].read_text(),
    ):
        assert "fixtureListUnusedSig" not in artifact

    # Prompt directory containing a known env secret omits display paths in recommended_playbook.
    secret_dir_prompts = tmp_path / "prompts-fixture-env-secret"
    shutil.copytree(generator.prompts_dir, secret_dir_prompts)
    path_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "secret_dir_path.db")),
        secret_dir_prompts,
        generator.datasets_dir,
    )
    path_gen.repo.db.migrate()
    path_run = _record(path_gen, ["opt_cache_layered_v1"])
    _row(path_gen, path_run, "opt_cache_layered_v1", passed_one_shot=True)
    path_out = path_gen.generate(output_dir=tmp_path / "secret_dir_reports")
    path_raw = path_out.metrics_json_path.read_text()
    path_summary = path_out.summary_path.read_text()
    path_bundle = RunReportBundle.model_validate_json(path_raw)
    assert path_bundle.recommended_playbook is not None
    assert path_bundle.recommended_playbook.manifest_hash_matches is True
    assert path_bundle.recommended_playbook.manifest_path is None
    assert path_bundle.recommended_playbook.template_path is None
    assert path_bundle.recommended_playbook.static_prefix_path is None
    assert "fixture-env-secret" not in path_raw
    assert "fixture-env-secret" not in path_summary

    # Uppercase SHA-256 digests in trials/config/suite match lowercase digests without conflict.
    upper_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "upper_sha.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    upper_gen.repo.db.migrate()
    suite_obj = load_benchmark_suite(generator.datasets_dir)
    suite_hash = hashlib.sha256(
        json.dumps(suite_obj.model_dump(mode="json"), sort_keys=True, ensure_ascii=True).encode()
    ).hexdigest()
    upper_run = _record(upper_gen, [BASE])
    upper_run.config_json["suite_version"] = suite_obj.version
    upper_run.config_json["suite_sha256"] = suite_hash.upper()
    upper_gen.repo.upsert_eval_run(upper_run)
    _row(upper_gen, upper_run, BASE, passed_one_shot=True)
    with upper_gen.repo.db.connect() as conn:
        conn.execute(
            "UPDATE task_results SET variant_sha256 = UPPER(variant_sha256) WHERE run_id = ?",
            (upper_run.run_id,),
        )
    upper_bundle = upper_gen.build(upper_run.run_id)
    assert upper_bundle.suite_sha256 == suite_hash
    assert upper_bundle.variants[0].manifest_hash_matches is True
    assert upper_bundle.variants[0].variant_sha256 == upper_run.config_json["variant_hashes"][BASE]

    # Nested Markdown list/blockquote markers must scan in linear time under an enforced deadline.
    scan_script = (
        "from playbook.report.models import redact_unsafe_urls_in_text\n"
        "payload = ('- ' * 5000) + 'plain item\\n' + ('> ' * 5000) + ']:\\n' + ('[a\\n' * 5000)\n"
        "assert redact_unsafe_urls_in_text(payload) == payload\n"
    )
    subprocess.run([sys.executable, "-c", scan_script], timeout=2.0, check=True)


def test_task_metadata_merges_across_trials_and_reports_conflicts(
    generator: ReportGenerator, tmp_path: Path
) -> None:
    run = _record(generator, [BASE])
    # Trial 0 records valid category & expected_tools=[]; Trial 1 omits both.
    _row(
        generator,
        run,
        BASE,
        task_id="task-merge",
        trial_index=0,
        passed_one_shot=True,
        tool_calls_total=0,
        tool_calls_correct=0,
        trace_json={"category": "code_edit", "expected_tools": []},
    )
    _row(
        generator,
        run,
        BASE,
        task_id="task-merge",
        trial_index=1,
        passed_one_shot=True,
        tool_calls_total=0,
        tool_calls_correct=0,
        trace_json={},
    )
    # Trial 2 has an unusable whitespace-only tool name; earlier valid expected_tools=[] stays.
    _row(
        generator,
        run,
        BASE,
        task_id="task-merge",
        trial_index=2,
        passed_one_shot=True,
        tool_calls_total=0,
        tool_calls_correct=0,
        trace_json={"category": "code_edit", "expected_tools": ["   "]},
    )

    bundle = generator.build(run.run_id)
    metrics = bundle.variants[0].metrics
    assert set(metrics.by_category) == {"code_edit"}
    assert metrics.by_category["code_edit"].trials_total == 3
    assert metrics.tool_selection_accuracy == 1.0

    # Conflicting valid categories across trials for the same task must raise ReportError.
    cat_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "conflict_cat.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    cat_gen.repo.db.migrate()
    conflict_cat = _record(cat_gen, [BASE])
    _row(
        cat_gen,
        conflict_cat,
        BASE,
        task_id="task-conflict",
        trial_index=0,
        trace_json={"category": "code_edit"},
    )
    _row(
        cat_gen,
        conflict_cat,
        BASE,
        task_id="task-conflict",
        trial_index=1,
        trace_json={"category": "long_context"},
    )
    with pytest.raises(ReportError, match="Conflicting historical category metadata"):
        cat_gen.build(conflict_cat.run_id)

    # Conflicting expected_tools across trials for the same task must raise ReportError.
    tools_gen = ReportGenerator(
        PlaybookRepository(Database(tmp_path / "conflict_tools.db")),
        generator.prompts_dir,
        generator.datasets_dir,
    )
    tools_gen.repo.db.migrate()
    conflict_tools = _record(tools_gen, [BASE])
    _row(
        tools_gen,
        conflict_tools,
        BASE,
        task_id="task-tools",
        trial_index=0,
        trace_json={"category": "code_edit", "expected_tools": ["read_file"]},
    )
    _row(
        tools_gen,
        conflict_tools,
        BASE,
        task_id="task-tools",
        trial_index=1,
        trace_json={"category": "code_edit", "expected_tools": ["write_file"]},
    )
    with pytest.raises(ReportError, match="Conflicting historical expected_tools metadata"):
        tools_gen.build(conflict_tools.run_id)


def _delegation_receipt(*outcomes: str, truncated: bool = False) -> dict[str, object]:
    events = []
    for index, outcome in enumerate(outcomes):
        events.append(
            {
                "type": "item.completed",
                "item": {
                    "id": f"item_{index}",
                    "type": "mcp_tool_call",
                    "server": "playbook_delegate",
                    "tool": "delegate",
                    "status": "completed" if outcome == "success" else "failed",
                    "result": {"content": "private-tool-output"} if outcome == "success" else None,
                    "error": {
                        "message": (
                            "MCP tool call requires approval, but approval policy is never"
                            if outcome == "denied"
                            else "ordinary failure requesting approval from the application"
                        ),
                        "private": "private-tool-output",
                    }
                    if outcome != "success"
                    else None,
                },
            }
        )
    return {
        "category": "subagent_delegation",
        "expected_tools": ["delegate"],
        "tool_calls": [
            {"tool": "delegate", "is_error": outcome != "success"} for outcome in outcomes
        ],
        "tool_trace_truncated": False,
        "raw_events_truncated": truncated,
        "raw_events": events,
    }


@pytest.mark.parametrize(
    ("outcomes", "truncated", "denied", "fully_denied", "missing"),
    [
        (("failed",), False, 0, 0, 0),
        (("denied", "failed"), False, 1, 0, 0),
        (("denied", "success"), False, 1, 0, 0),
        (("denied",), True, 1, 0, 1),
        (("denied", "denied"), False, 2, 1, 0),
    ],
)
def test_report_distinguishes_delegation_approval_receipts(
    generator: ReportGenerator,
    outcomes: tuple[str, ...],
    truncated: bool,
    denied: int,
    fully_denied: int,
    missing: int,
) -> None:
    run = _record(generator, [BASE])
    _row(
        generator,
        run,
        BASE,
        tool_calls_total=len(outcomes),
        error_count=len(outcomes),
        trace_json=_delegation_receipt(*outcomes, truncated=truncated),
    )
    bundle = generator.build(run.run_id)
    limitation = bundle.delegation_approval_limitation
    if not denied:
        assert limitation is None
        assert bundle.variants[0].weaknesses
        return
    assert limitation is not None
    evidence = limitation.categories["subagent_delegation"]
    assert evidence.denied_calls == denied
    assert evidence.other_completed_calls == len(outcomes) - denied
    assert evidence.trials_all_calls_denied == fully_denied
    assert evidence.trials_with_incomplete_evidence == missing
    assert bool(limitation.excluded_categories) == bool(fully_denied)
    assert bundle.variants[0].weaknesses == []
    assert bundle.variants[0].matched_approval_comparison is None


@pytest.mark.parametrize("missing_receipt", [False, True])
def test_report_keeps_observed_matrix_and_requires_matched_approval_scope(
    generator: ReportGenerator, tmp_path: Path, missing_receipt: bool
) -> None:
    run = _record(generator, [BASE, ABLATION, TIE])
    for variant, tokens in [(BASE, 100), (ABLATION, 125), (TIE, 200)]:
        receipt = _delegation_receipt("denied")
        if missing_receipt and variant == TIE:
            del receipt["raw_events"]
        _row(
            generator,
            run,
            variant,
            task_id="delegation-task",
            tool_calls_total=1,
            error_count=1,
            input_tokens=500,
            trace_json=receipt,
        )
        _row(
            generator,
            run,
            variant,
            task_id="other-task" if variant == TIE else "matched-task",
            passed_one_shot=variant != BASE,
            input_tokens=tokens,
            trace_json={"category": "code_edit", "expected_tools": []},
        )
    bundle = generator.build(run.run_id)
    variants = {variant.variant_id: variant for variant in bundle.variants}
    limitation = bundle.delegation_approval_limitation
    assert limitation is not None
    evidence = limitation.categories["subagent_delegation"]
    assert evidence.trials == 3
    assert evidence.trials_with_incomplete_evidence == int(missing_receipt)
    assert variants[TIE].matched_approval_comparison is None
    assert variants[ABLATION].metrics.trials_total == 2
    assert variants[ABLATION].metrics.total_tokens == 625
    assert variants[ABLATION].metrics.by_category["subagent_delegation"].one_shot_pass_rate == 0
    comparison = variants[ABLATION].matched_approval_comparison
    if missing_receipt:
        assert limitation.excluded_categories == []
        assert comparison is None
        assert bundle.recommendation_basis == "full_observed_matrix"
        tie_evidence = variants[TIE].delegation_approval["subagent_delegation"]
        assert tie_evidence.denied_calls == 0
        assert tie_evidence.trials_with_incomplete_evidence == 1
        assert not any("subagent_delegation" in weakness for weakness in variants[TIE].weaknesses)
    else:
        assert limitation.excluded_categories == ["subagent_delegation"]
        assert (limitation.remaining_passes, limitation.remaining_trials) == (2, 3)
        assert comparison is not None
        assert (comparison.passes, comparison.baseline_passes, comparison.trials) == (1, 0, 1)
        assert (comparison.runner_tokens, comparison.baseline_runner_tokens) == (125, 100)
        assert comparison.runner_token_delta_pct == 25.0
        assert bundle.recommendation_basis == "matched_after_approval_exclusions"
        assert any(item.key_metrics["total_tokens"] == 125 for item in bundle.recommendations)

    paths = generator.write(bundle, tmp_path / "reports")
    for path in paths.run_dir.rglob("*"):
        if path.is_file():
            assert "private-tool-output" not in path.read_text()
    summary = paths.summary_path.read_text()
    assert "explicit delegation approval denials" in summary
    if not missing_receipt:
        assert "+25.00%" in summary
