"""CLI entry point for Poteto Agent Prompt Playbook."""

import asyncio
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from rich.text import Text

from playbook import __version__
from playbook.analyze import AnalyzeMode, AnalyzePipeline, AnalyzeSummary
from playbook.analyze.taxonomy import DIMENSIONS
from playbook.config import Settings, get_settings
from playbook.eval.engine import EvalEngine
from playbook.eval.models import EvalProvider, EvalRunSummary
from playbook.exceptions import (
    BudgetExceededError,
    IngestError,
    PlaybookError,
    RateLimitError,
    ReportError,
    SandboxViolationError,
    StorageError,
    UserHandoffRequiredError,
)
from playbook.ingest.models import IngestSource
from playbook.ingest.pipeline import IngestPipeline
from playbook.logging import configure_logging
from playbook.prompts import (
    TASK_CATEGORIES,
    LoadedPromptVariant,
    PromptValidationError,
    check_prompt_leakage,
    diff_variants,
    load_all_variants,
    load_benchmark_suite,
    validate_ingested_evidence,
)
from playbook.report import ReportGenerator
from playbook.storage import Database, PlaybookRepository

app = typer.Typer(
    name="playbook",
    help="Poteto Agent Prompt Playbook: X.com ingestion, analysis, OpenAI OAuth eval & reporting.",
    no_args_is_help=True,
)
prompts_app = typer.Typer(help="Manage and validate prompt variants.")
app.add_typer(prompts_app, name="prompts")

console = Console()


def _load_context(db_path: Path | None = None) -> tuple[Settings, Database, PlaybookRepository]:
    settings = get_settings()
    if db_path is not None:
        settings = settings.model_copy(update={"db_path": db_path})
    configure_logging(settings.log_level)
    db = Database(settings.db_path)
    repo = PlaybookRepository(db)
    return settings, db, repo


@app.command()
def version() -> None:
    """Print package version."""
    console.print(f"poteto-agent-prompt-playbook {__version__}")


@app.command("init-db")
def init_db(
    db_path: Annotated[
        Path | None,
        typer.Option("--db-path", help="Override SQLite database path."),
    ] = None,
) -> None:
    """Initialize SQLite database and apply pending schema migrations."""
    settings, db, repo = _load_context(db_path)
    applied = db.migrate()
    counts = repo.counts()
    console.print(
        f"[green]Database ready:[/green] {settings.db_path} "
        f"(applied migrations: {applied or 'none'})"
    )
    console.print(f"Table counts: {counts}")


@app.command()
def doctor() -> None:
    """Check local tool prerequisites (ego-browser, codex OAuth, SQLite DB)."""
    settings = get_settings()
    table = Table(title="Playbook Environment Check")
    table.add_column("Component", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Details")

    ego_path = shutil.which(settings.ego_browser_bin)
    table.add_row(
        "ego-browser",
        "[green]OK[/green]" if ego_path else "[red]MISSING[/red]",
        ego_path or f"Not found in PATH ({settings.ego_browser_bin})",
    )

    codex_path = shutil.which(settings.codex_bin)
    codex_status = "[red]MISSING[/red]"
    codex_detail = f"Not found in PATH ({settings.codex_bin})"
    if codex_path:
        try:
            proc = subprocess.run(
                [codex_path, "login", "status"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            output = (proc.stdout or proc.stderr).strip()
            if proc.returncode == 0:
                codex_status = "[green]OK[/green]"
            else:
                codex_status = "[yellow]UNAUTHENTICATED[/yellow]"
            codex_detail = f"{codex_path} — {output}"
        except (OSError, subprocess.SubprocessError) as exc:
            codex_status = "[yellow]ERROR[/yellow]"
            codex_detail = str(exc)
    table.add_row("codex (OAuth)", codex_status, codex_detail)

    db_exists = settings.db_path.exists()
    table.add_row(
        "SQLite DB",
        "[green]READY[/green]" if db_exists else "[yellow]UNINITIALIZED[/yellow]",
        str(settings.db_path),
    )
    console.print(table)


@app.command()
def ingest(
    handle: Annotated[str | None, typer.Option("--handle", help="X handle.")] = None,
    source: Annotated[IngestSource, typer.Option("--source")] = IngestSource.EGO_BROWSER,
    incremental: Annotated[
        bool,
        typer.Option("--incremental/--full", help="Stop at the stored timeline watermark."),
    ] = True,
    input_file: Annotated[
        Path | None,
        typer.Option("--input", help="Local JSON snapshot path when --source file."),
    ] = None,
    max_posts: Annotated[int, typer.Option("--max-posts", min=1)] = 100,
    max_scrolls: Annotated[int, typer.Option("--max-scrolls", min=1)] = 30,
    skip_links: Annotated[
        bool, typer.Option("--skip-links", help="Archive link references without fetching bodies.")
    ] = False,
    refresh_links: Annotated[
        bool, typer.Option("--refresh-links", help="Fetch archived links again.")
    ] = False,
    db_path: Annotated[Path | None, typer.Option("--db-path")] = None,
) -> None:
    """Ingest public X posts via ego-browser or a local snapshot file."""
    if (source == IngestSource.FILE) != (input_file is not None):
        raise typer.BadParameter("--input is required for --source file and applies only to it.")
    if skip_links and refresh_links:
        raise typer.BadParameter("Choose either --skip-links or --refresh-links.")
    try:
        settings, db, repo = _load_context(db_path)
        db.migrate()
        summary = asyncio.run(
            IngestPipeline(settings, repo).run(
                handle or settings.ingest_handle,
                source,
                incremental=incremental,
                input_path=input_file,
                max_posts=max_posts,
                max_scrolls=max_scrolls,
                skip_links=skip_links,
                refresh_links=refresh_links,
            )
        )
    except UserHandoffRequiredError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=3) from exc
    except (IngestError, StorageError, OSError) as exc:
        typer.echo(f"Ingest failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except ValidationError as exc:
        typer.echo("Invalid configuration. Check the PLAYBOOK_ settings.", err=True)
        raise typer.Exit(code=2) from exc

    table = Table(title=f"Ingest @{summary.handle} · {summary.source}")
    table.add_column("Metric")
    table.add_column("Result")
    table.add_row("Posts fetched", str(summary.posts_fetched))
    table.add_row("Posts new", str(summary.posts_new))
    if summary.posts_invalid:
        table.add_row("Posts invalid", str(summary.posts_invalid))
    table.add_row("Newest tweet ID", summary.newest_tweet_id or "—")
    table.add_row("Oldest tweet ID", summary.oldest_tweet_id or "—")
    table.add_row(
        "Links OK / failed / skipped",
        f"{summary.links_ok} / {summary.links_failed} / {summary.links_skipped}",
    )
    console.print(table)
    if summary.cursor_deferred:
        reason = (
            "the snapshot contained invalid posts"
            if summary.posts_invalid
            else "the scan ended before reaching the previous boundary"
        )
        console.print(f"Watermark held because {reason}.")


@app.command()
def analyze(
    since_last: Annotated[
        bool,
        typer.Option("--since-last/--all", help="Skip sources with unchanged successful analysis."),
    ] = True,
    handle: Annotated[
        str | None, typer.Option("--handle", help="Limit analysis to this X handle.")
    ] = None,
    mode: Annotated[AnalyzeMode, typer.Option("--mode")] = AnalyzeMode.HEURISTIC,
    export: Annotated[
        Path | None, typer.Option("--export", help="Catalog path (.md or .json).")
    ] = None,
    db_path: Annotated[Path | None, typer.Option("--db-path")] = None,
) -> None:
    """Analyze archived posts and links across eight prompt optimization dimensions."""
    if export is not None and export.suffix.lower() not in {".md", ".json"}:
        raise typer.BadParameter("Expected a .md or .json catalog path.", param_hint="--export")
    try:
        settings, db, repo = _load_context(db_path)
        db.migrate()
        pipeline = AnalyzePipeline(settings, repo, mode)
        try:
            summary = pipeline.run(since_last=since_last, handle=handle)
        except (BudgetExceededError, RateLimitError, SandboxViolationError):
            _render_analysis_summary(pipeline.summary)
            raise
        _render_analysis_summary(summary)
        if export is not None:
            pipeline.export_catalog(export, handle=handle)
    except (BudgetExceededError, RateLimitError, SandboxViolationError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=3) from exc
    except (PlaybookError, OSError) as exc:
        typer.echo(f"Analysis failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except ValidationError as exc:
        typer.echo("Invalid configuration or analysis data.", err=True)
        raise typer.Exit(code=2) from exc
    if summary.errors:
        raise typer.Exit(code=1)


def _render_analysis_summary(summary: AnalyzeSummary) -> None:
    table = Table(title="Prompt and Agent Analysis")
    table.add_column("Metric")
    table.add_column("Result", justify="right")
    table.add_row("Units scanned", str(summary.units_scanned))
    table.add_row("Relevant units", str(summary.relevant))
    table.add_row("Skipped units", str(summary.skipped))
    for spec in DIMENSIONS:
        table.add_row(
            f"{spec.code} {spec.dimension}",
            str(summary.techniques_by_dimension.get(spec.dimension, 0)),
        )
    table.add_row("Tokens used", str(summary.usage.total))
    table.add_row("Errors", str(summary.errors))
    console.print(table)


def _load_cli_variants(prompts_dir: Path | None) -> dict[str, LoadedPromptVariant]:
    return load_all_variants(prompts_dir or get_settings().prompts_dir)


def _render_variants(variants: dict[str, LoadedPromptVariant]) -> None:
    table = Table(title=f"Prompt variants ({len(variants)})")
    table.add_column("ID", no_wrap=True)
    for column in ("Category", "Dimensions", "Est. tokens"):
        table.add_column(column)
    codes = {spec.dimension: spec.code for spec in DIMENSIONS}
    for variant in variants.values():
        manifest = variant.manifest
        table.add_row(
            manifest.id,
            manifest.category,
            ", ".join(codes[item] for item in manifest.target_dimensions) or "—",
            str(variant.estimated_tokens),
        )
    console.print(table)


@prompts_app.command("validate")
def prompts_validate(
    prompts_dir: Annotated[Path | None, typer.Option("--prompts-dir")] = None,
    datasets_dir: Annotated[Path | None, typer.Option("--datasets-dir")] = None,
    suite: Annotated[str, typer.Option("--suite")] = "default",
    db_path: Annotated[Path | None, typer.Option("--db-path")] = None,
    handle: Annotated[str | None, typer.Option("--handle")] = None,
) -> None:
    """Validate prompt variants, evidence, and benchmark leakage."""
    try:
        settings = get_settings()
        variants = load_all_variants(prompts_dir or settings.prompts_dir)
        benchmark = load_benchmark_suite(datasets_dir or settings.datasets_dir, suite)
        if violations := check_prompt_leakage(variants, benchmark):
            raise PromptValidationError("Benchmark leakage:\n" + "\n".join(violations))
        validate_ingested_evidence(
            variants, db_path or settings.db_path, handle=handle or settings.ingest_handle
        )
    except (PromptValidationError, ValidationError) as exc:
        typer.echo(f"Validation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    _render_variants(variants)
    table = Table(title=f"Benchmark {benchmark.suite_name} v{benchmark.version}")
    table.add_column("Category")
    table.add_column("Tasks", justify="right")
    counts = Counter(task.category for task in benchmark.tasks)
    for category in TASK_CATEGORIES:
        table.add_row(category, str(counts[category]))
    table.add_row("Total", str(len(benchmark.tasks)))
    console.print(table)


@prompts_app.command("list")
def prompts_list(
    prompts_dir: Annotated[Path | None, typer.Option("--prompts-dir")] = None,
) -> None:
    """List prompt variants and their default render sizes."""
    try:
        _render_variants(_load_cli_variants(prompts_dir))
    except (PromptValidationError, ValidationError) as exc:
        typer.echo(f"Could not list variants: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@prompts_app.command("diff")
def prompts_diff(
    base_id: str,
    target_id: str,
    prompts_dir: Annotated[Path | None, typer.Option("--prompts-dir")] = None,
) -> None:
    """Compare two default renders and summarize optimization changes."""
    try:
        variants = _load_cli_variants(prompts_dir)
        diff = diff_variants(variants[base_id], variants[target_id])
    except KeyError as exc:
        typer.echo(f"Unknown variant: {exc.args[0]}", err=True)
        raise typer.Exit(code=1) from exc
    except (PromptValidationError, ValidationError) as exc:
        typer.echo(f"Could not diff variants: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    console.print(
        f"{diff.char_delta:+d} characters, {diff.token_delta:+d} estimated tokens "
        f"({diff.token_delta_pct:+.1f}%, default system-prompt estimate)"
    )
    if diff.added_dimensions:
        console.print("Added dimensions", Text(", ".join(diff.added_dimensions)))
    if diff.added_techniques:
        console.print("Added techniques", Text(", ".join(diff.added_techniques)))
    if diff.reasoning_effort_change:
        before, after = diff.reasoning_effort_change
        console.print(f"Reasoning effort {before or 'default'} → {after or 'default'}")
    for label, changes in (
        ("Tool description changes", diff.tool_description_changes),
        ("Layered skill changes", diff.layered_skill_changes),
    ):
        if changes:
            typer.echo(label)
        for key, (old, new) in changes.items():
            if old is not None:
                typer.echo(f"  - {key} = {old!r}")
            if new is not None:
                typer.echo(f"  + {key} = {new!r}")
    if diff.unified_diff:
        typer.echo(diff.unified_diff)


@app.command("eval")
def run_eval(
    provider: Annotated[EvalProvider, typer.Option("--provider")] = "codex-oauth",
    suite: Annotated[str, typer.Option("--suite")] = "default",
    variants: Annotated[
        str, typer.Option("--variants", help="Comma-separated IDs or all.")
    ] = "all",
    tasks: Annotated[str | None, typer.Option("--tasks", help="Comma-separated task IDs.")] = None,
    runs: Annotated[int, typer.Option("--runs", min=1)] = 1,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    judge: Annotated[bool, typer.Option("--judge/--no-judge")] = True,
    db_path: Annotated[Path | None, typer.Option("--db-path")] = None,
    prompts_dir: Annotated[Path | None, typer.Option("--prompts-dir")] = None,
    datasets_dir: Annotated[Path | None, typer.Option("--datasets-dir")] = None,
) -> None:
    """Evaluate prompt variants with a validated and budgeted trial matrix."""
    engine: EvalEngine | None = None
    try:
        settings = get_settings()
        if db_path is not None:
            settings.db_path = db_path
        loaded = load_all_variants(prompts_dir or settings.prompts_dir)
        if variants != "all":
            ids = list(dict.fromkeys(item.strip() for item in variants.split(",")))
            if unknown := set(ids) - loaded.keys():
                raise PromptValidationError(f"Unknown variant IDs: {', '.join(sorted(unknown))}")
            loaded = {key: loaded[key] for key in ids}
        benchmark = load_benchmark_suite(datasets_dir or settings.datasets_dir, suite)
        task_ids = [item.strip() for item in tasks.split(",")] if tasks is not None else None
        engine = EvalEngine(settings, use_judge=judge)
        if not dry_run:
            _render_eval_summary(engine.run(benchmark, loaded, provider, runs, task_ids=task_ids))
            return
        plan = engine.dry_run(benchmark, loaded, provider, runs, task_ids=task_ids)
        table = Table(title=f"Evaluation dry run — {plan.suite_name}")
        table.add_column("Estimate")
        table.add_column("Value")
        for label, value in (
            ("Provider", plan.provider),
            ("Model", plan.model),
            ("Variants", ", ".join(plan.variant_ids)),
            ("Tasks", str(len(plan.task_ids))),
            ("Trials", str(plan.total_trials)),
            ("Input tokens", f"{plan.estimated_input_tokens:,}"),
            ("Output tokens", f"{plan.estimated_output_tokens:,}"),
            ("Total tokens", f"{plan.estimated_total_tokens:,}"),
            ("Cost", f"${plan.estimated_cost_usd:.6f}"),
            ("Token budget", "Within budget" if plan.within_token_budget else "Over budget"),
            ("Cost budget", "Within budget" if plan.within_cost_budget else "Over budget"),
        ):
            table.add_row(label, value)
        console.print(table)
        for warning in plan.warnings:
            console.print(Text(warning, style="yellow"))
    except (BudgetExceededError, RateLimitError) as exc:
        if engine and engine.last_summary:
            _render_eval_summary(engine.last_summary)
        console.print(Text(str(exc), style="red"))
        raise typer.Exit(code=3) from exc
    except (PlaybookError, ValidationError, OSError) as exc:
        console.print(Text(str(exc), style="red"))
        raise typer.Exit(code=2) from exc


def _render_eval_summary(summary: EvalRunSummary) -> None:
    run = summary.run
    table = Table(title=f"{run.run_id} — {run.status}")
    for column in ("Variant", "Trials", "Pass@1", "Intent", "Tokens", "Est. cost"):
        table.add_column(column)
    for item in summary.variants:
        table.add_row(
            item.variant_id,
            str(item.trials_total),
            f"{item.one_shot_pass_rate:.1%}",
            f"{item.intent_fulfillment_rate:.1%}"
            if item.intent_fulfillment_rate is not None
            else "N/A",
            f"{item.total_tokens:,}",
            f"${item.estimated_cost_usd:.6f}",
        )
    console.print(table)
    console.print(
        f"Run usage including judge: {run.total_tokens:,} tokens, "
        f"${run.estimated_cost_usd:.6f} estimated."
    )


@app.command()
def report(
    run_id: Annotated[str, typer.Option("--run-id", help="Eval run ID or 'latest'.")] = "latest",
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Output directory (defaults to PLAYBOOK_REPORTS_DIR)."),
    ] = None,
    db_path: Annotated[Path | None, typer.Option("--db-path")] = None,
    prompts_dir: Annotated[Path | None, typer.Option("--prompts-dir")] = None,
    datasets_dir: Annotated[Path | None, typer.Option("--datasets-dir")] = None,
    suite: Annotated[
        str | None, typer.Option("--suite", help="Current suite metadata override.")
    ] = None,
    immutable_db: Annotated[
        bool,
        typer.Option(
            "--immutable-db",
            help="Open a closed SQLite archive with immutable=1 (no WAL/SHM sidecars).",
        ),
    ] = False,
) -> None:
    """Generate per-variant detailed reports and a cross-variant comparison."""
    try:
        settings, _db, repo = _load_context(db_path)
        if not settings.db_path.exists():
            raise ReportError("No evaluation run found (database missing).")
        generator = ReportGenerator(
            repo,
            prompts_dir or settings.prompts_dir,
            datasets_dir or settings.datasets_dir,
            immutable_db=immutable_db,
        )
        bundle = generator.build(run_id, suite=suite)
        paths = generator.write(bundle, output or settings.reports_dir)
    except (PlaybookError, ValidationError, OSError) as exc:
        Console(stderr=True).print(Text(str(exc), style="red"))
        raise typer.Exit(code=2) from exc

    table = Table(title=Text(f"Report for {bundle.run_id} — {bundle.status}"))
    table.add_column("Artifact or metric")
    table.add_column("Result")
    table.add_row("Summary", Text(str(paths.summary_path)))
    table.add_row("Metrics JSON", Text(str(paths.metrics_json_path)))
    table.add_row("Variant reports", str(len(paths.variant_paths)))
    rankings = bundle.rankings["one_shot_pass_rate"]
    if rankings:
        best = rankings[0]
        metrics = next(item.metrics for item in bundle.variants if item.variant_id == best)
        top = f"{best} · {metrics.one_shot_pass_rate:.1%} · {metrics.total_tokens:,} tokens"
    else:
        top = "N/A"
    table.add_row("Top pass@1", Text(top))
    console.print(table)
    for warning in bundle.warnings:
        console.print(Text(warning, style="yellow"))
