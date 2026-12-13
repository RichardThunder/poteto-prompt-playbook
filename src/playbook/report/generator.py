"""Reconstruct reports from SQLite and publish Markdown and JSON artifacts."""

import ctypes
import hashlib
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from tempfile import mkdtemp

from playbook.eval.metrics import aggregate_variant_metrics, prices_from_run_config
from playbook.eval.models import METRICS_SCHEMA_VERSION, VariantMetrics
from playbook.eval.runners import provider_instructions, system_instructions
from playbook.exceptions import ConfigError, PromptValidationError, ReportError
from playbook.prompts import load_all_variants, load_benchmark_suite
from playbook.prompts.datasets import TASK_CATEGORIES, BenchmarkTask
from playbook.prompts.models import EvidenceRef, LoadedPromptVariant
from playbook.report.analysis import (
    ExcerptSanitizer,
    ablation_effect,
    aggregate_input_breakdown,
    pareto_entries,
    scenario_recommendations,
    summarize_traces,
    trace_count,
    validate_trial,
)
from playbook.report.approval import delegation_approval_by_category, matched_approval_comparison
from playbook.report.models import (
    DelegationApprovalEvidence,
    DelegationApprovalLimitation,
    GeneratedReportPaths,
    MatchedApprovalComparison,
    PlaybookTemplate,
    Recommendation,
    ResolvedEvidenceRef,
    RunReportBundle,
    TokenBreakdown,
    VariantReportData,
)
from playbook.report.render import render_summary, render_variant
from playbook.storage.models import TaskResultRecord, utc_now_iso
from playbook.storage.repository import PlaybookRepository

_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")
_METRICS_SCHEMA_VERSION = re.compile(r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$")


def _is_safe_segment(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value) is not None and not value.endswith(
        "."
    )


def _check_segment(value: str, label: str, *, sanitize: ExcerptSanitizer | None = None) -> None:
    if not _is_safe_segment(value) or (
        sanitize is not None and sanitize.has_sensitive_content(value)
    ):
        raise ReportError(f"Unsafe {label}.")


def _validate_report_directory(run_dir: Path, expected_run_id: str) -> None:
    """Only allow artifacts recorded by a previous report for the same run."""
    for artifact in run_dir.iterdir():
        if artifact.is_symlink():
            raise ReportError("Report artifact is a symbolic link.")
        if artifact.name == "variants" and artifact.is_dir():
            for variant_file in artifact.iterdir():
                if variant_file.is_symlink():
                    raise ReportError("Report artifact is a symbolic link.")
    metrics_path = run_dir / "metrics.json"
    if not metrics_path.is_file():
        raise ReportError("Cannot verify existing report ownership.")
    try:
        recorded = json.loads(metrics_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ReportError("Cannot verify existing report ownership.") from None
    if (
        not isinstance(recorded, dict)
        or recorded.get("run_id") != expected_run_id
        or not isinstance(recorded.get("variants"), list)
    ):
        raise ReportError("Cannot verify existing report ownership.")
    owned_variants: set[str] = set()
    for entry in recorded["variants"]:
        if not isinstance(entry, dict) or not isinstance(
            variant_id := entry.get("variant_id"), str
        ):
            raise ReportError("Cannot verify existing report ownership.")
        _check_segment(variant_id, "variant ID")
        owned_variants.add(f"{variant_id}.md")
    for artifact in run_dir.iterdir():
        if artifact.name in {"summary.md", "metrics.json"} and artifact.is_file():
            continue
        if artifact.name != "variants" or not artifact.is_dir():
            raise ReportError("Unexpected report artifact.")
        for variant_file in artifact.iterdir():
            if not variant_file.is_file() or variant_file.name not in owned_variants:
                raise ReportError("Unexpected report artifact.")


def _exchange_report_directories(staged_run: Path, run_dir: Path) -> None:
    """Atomically exchange two directories on the same filesystem."""
    source, destination = os.fsencode(staged_run), os.fsencode(run_dir)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = libc.renamex_np(source, destination, ctypes.c_uint(0x00000002))  # RENAME_SWAP
    elif sys.platform.startswith("linux"):
        at_fdcwd = ctypes.c_int(-100)
        result = libc.renameat2(
            at_fdcwd,
            source,
            at_fdcwd,
            destination,
            ctypes.c_uint(2),  # RENAME_EXCHANGE
        )
    else:
        raise ReportError(f"Atomic report replacement is unavailable on {sys.platform}.")
    if result != 0:
        errno = ctypes.get_errno()
        raise OSError(errno, os.strerror(errno))


@dataclass(frozen=True)
class _TaskMetadata:
    category: str
    expected_tools: tuple[str, ...] | None


@dataclass(frozen=True)
class _VariantVerification:
    manifest_matches: bool
    instructions_verified: bool
    rendered_instructions: str | None
    omission_reason: str | None
    warning: str | None


def _verify_variant_manifest(
    variant_id: str,
    provider: str,
    recorded_variant_sha: str,
    loaded: LoadedPromptVariant | None,
    recorded_instruction_hash: str | None,
) -> _VariantVerification:
    if loaded is None:
        return _VariantVerification(
            manifest_matches=False,
            instructions_verified=False,
            rendered_instructions=None,
            omission_reason="Local prompt manifest is missing, so the local template is omitted.",
            warning=f"{variant_id}: current prompt manifest missing or unavailable.",
        )
    if loaded.content_sha256 != recorded_variant_sha:
        return _VariantVerification(
            manifest_matches=False,
            instructions_verified=False,
            rendered_instructions=None,
            omission_reason=(
                "Local prompt manifest hash differs from the recorded run, so the local "
                "template is omitted."
            ),
            warning=(
                f"{variant_id}: current prompt manifest hash differs from the recorded variant."
            ),
        )
    rendered = provider_instructions(provider, loaded)
    if recorded_instruction_hash is not None:
        if hashlib.sha256(rendered.encode()).hexdigest() != recorded_instruction_hash:
            shared = system_instructions(loaded)
            if (
                rendered != shared
                and hashlib.sha256(shared.encode()).hexdigest() == recorded_instruction_hash
            ):
                return _VariantVerification(
                    manifest_matches=True,
                    instructions_verified=False,
                    rendered_instructions=None,
                    omission_reason=(
                        "Omitted because this run's recorded instruction digest covers only the "
                        "shared instructions and does not verify the provider-specific evaluated "
                        "instructions."
                    ),
                    warning=(
                        f"{variant_id}: recorded instruction digest covers only the shared "
                        "instructions rather than the provider-specific evaluated instructions."
                    ),
                )
            return _VariantVerification(
                manifest_matches=True,
                instructions_verified=False,
                rendered_instructions=None,
                omission_reason=(
                    "Omitted because the local evaluated instructions differ from the recorded "
                    "instruction digest."
                ),
                warning=(
                    f"{variant_id}: current evaluated instructions differ from the recorded "
                    "instruction digest."
                ),
            )
        return _VariantVerification(
            manifest_matches=True,
            instructions_verified=True,
            rendered_instructions=rendered,
            omission_reason=None,
            warning=None,
        )
    if len(loaded.manifest.tool_descriptions_override) > 1:
        return _VariantVerification(
            manifest_matches=True,
            instructions_verified=False,
            rendered_instructions=None,
            omission_reason=(
                "Omitted because this historical run has no recorded instruction digest to "
                "verify the original tool description override order."
            ),
            warning=(
                f"{variant_id}: historical run has no recorded instruction digest to verify "
                "tool description override order."
            ),
        )
    return _VariantVerification(
        manifest_matches=True,
        instructions_verified=True,
        rendered_instructions=rendered,
        omission_reason=None,
        warning=None,
    )


def _recommended_playbook(
    recommendations: list[Recommendation],
    variants: list[VariantReportData],
    manifests: dict[str, LoadedPromptVariant],
    verifications: dict[str, _VariantVerification],
    sanitize: ExcerptSanitizer,
    prompts_dir: Path,
) -> PlaybookTemplate | None:
    if not recommendations:
        return None
    selected = next(
        (item for item in recommendations if item.scenario == "balanced"),
        recommendations[0],
    )
    variant = next((item for item in variants if item.variant_id == selected.variant_id), None)
    if variant is None:
        return None
    loaded = manifests.get(selected.variant_id)
    verification = verifications[variant.variant_id]
    rendered = verification.rendered_instructions
    if not verification.instructions_verified or loaded is None or rendered is None:
        return PlaybookTemplate(
            scenario=selected.scenario,
            variant_id=variant.variant_id,
            variant_sha256=variant.variant_sha256,
            manifest_hash_matches=loaded is not None and verification.manifest_matches,
            instructions_verified=False,
            manifest_path=None,
            template_path=None,
            static_prefix_path=None,
            rendered_prompt=None,
            omission_reason=verification.omission_reason,
        )
    manifest_dir = loaded.manifest_path.parent
    template_path = manifest_dir / loaded.manifest.template_file
    static_prefix_path = (
        manifest_dir / loaded.manifest.static_prefix_file
        if loaded.manifest.static_prefix_file
        else None
    )

    def _safe_display_path(path: Path | None) -> str | None:
        if path is None:
            return None
        root = prompts_dir.resolve()
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            return None
        display = (Path(root.name) / resolved.relative_to(root)).as_posix()
        return None if sanitize.has_sensitive_content(display) else display

    sensitive = any(
        sanitize.has_sensitive_content(part)
        for part in (
            rendered,
            loaded.template,
            loaded.static_prefix,
            loaded.system_prompt,
            *loaded.manifest.tool_descriptions_override.keys(),
            *loaded.manifest.tool_descriptions_override.values(),
            *loaded.manifest.layered_skills.keys(),
            *loaded.manifest.layered_skills.values(),
        )
    )
    return PlaybookTemplate(
        scenario=selected.scenario,
        variant_id=variant.variant_id,
        variant_sha256=variant.variant_sha256,
        manifest_hash_matches=True,
        instructions_verified=True,
        manifest_path=_safe_display_path(loaded.manifest_path),
        template_path=_safe_display_path(template_path),
        static_prefix_path=_safe_display_path(static_prefix_path),
        rendered_prompt=None if sensitive else rendered,
        omission_reason=(
            "Omitted because the local prompt instructions contain credential-like content."
            if sensitive
            else None
        ),
    )


def _resolve_evidence(
    ref: EvidenceRef, repo: PlaybookRepository, sanitize: ExcerptSanitizer
) -> ResolvedEvidenceRef:
    url, title = None, None
    if ref.source_kind == "ingested_tweet":
        url = repo.get_archived_tweet_url(ref.ref_id)
    elif ref.source_kind == "ingested_link":
        url, title = repo.get_archived_link_source(ref.ref_id)
    return ResolvedEvidenceRef(
        source_kind=ref.source_kind,
        ref_id=ref.ref_id,
        note=sanitize.text(ref.note, 400) or "[redacted]",
        url=sanitize.safe_url(url),
        title=sanitize.text(title, 200) if isinstance(title, str) else None,
    )


def _merge_task_metadata(
    rows: list[TaskResultRecord],
    tasks: dict[str, BenchmarkTask],
    *,
    run_id: str,
    sanitize: ExcerptSanitizer,
) -> dict[str, _TaskMetadata]:
    by_task: dict[str, list[TaskResultRecord]] = defaultdict(list)
    for row in rows:
        by_task[row.task_id].append(row)
    merged: dict[str, _TaskMetadata] = {}
    for task_id, task_rows in by_task.items():
        safe_task_id = sanitize.text(task_id, 120) or "[redacted]"
        task = tasks.get(task_id)
        categories: set[str] = set()
        explicit_tools: set[tuple[str, ...]] = set()
        legacy_zero_call: set[bool] = set()
        for row in task_rows:
            persisted_category = row.trace_json.get("category")
            if isinstance(persisted_category, str) and persisted_category in TASK_CATEGORIES:
                categories.add(persisted_category)
            expected = row.trace_json.get("expected_tools")
            if isinstance(expected, list) and all(
                isinstance(tool, str) and bool(tool.strip()) for tool in expected
            ):
                explicit_tools.add(tuple(tool.strip() for tool in expected))
            if row.tool_calls_total == 0:
                for rate_field in ("tool_selection_accuracy", "argument_validity_rate"):
                    if rate_field not in row.trace_json:
                        continue
                    rate_val = row.trace_json[rate_field]
                    if type(rate_val) not in (int, float) or rate_val not in (0.0, 1.0):
                        raise ReportError(
                            f"Conflicting historical expected_tools metadata for task "
                            f"{safe_task_id!r} in run {run_id!r}."
                        )
                    # True means tools were expected (0.0 on zero calls); False means none expected.
                    legacy_zero_call.add(rate_val == 0.0)
        if len(categories) > 1:
            raise ReportError(
                f"Conflicting historical category metadata for task {safe_task_id!r} "
                f"in run {run_id!r}."
            )
        if len(explicit_tools) > 1 or len(legacy_zero_call) > 1:
            raise ReportError(
                f"Conflicting historical expected_tools metadata for task {safe_task_id!r} "
                f"in run {run_id!r}."
            )
        if explicit_tools:
            tools = next(iter(explicit_tools))
            if legacy_zero_call and next(iter(legacy_zero_call)) != bool(tools):
                raise ReportError(
                    f"Conflicting historical expected_tools metadata for task {safe_task_id!r} "
                    f"in run {run_id!r}."
                )
            if task is not None and tools != tuple(task.expected_tools):
                raise ReportError(
                    f"Conflicting historical expected_tools metadata for task {safe_task_id!r} "
                    f"in run {run_id!r}."
                )
        elif legacy_zero_call:
            expects_tools = next(iter(legacy_zero_call))
            if task is not None and expects_tools != bool(task.expected_tools):
                raise ReportError(
                    f"Conflicting historical expected_tools metadata for task {safe_task_id!r} "
                    f"in run {run_id!r}."
                )
            tools = ("unknown",) if expects_tools else ()
        elif task is not None:
            tools = tuple(task.expected_tools)
        else:
            tools = None
        if categories:
            category = next(iter(categories))
            if task is not None and category != task.category:
                raise ReportError(
                    f"Conflicting historical category metadata for task {safe_task_id!r} "
                    f"in run {run_id!r}."
                )
        else:
            category = task.category if task is not None else "unknown"
        merged[task_id] = _TaskMetadata(category, tools)
    return merged


def _variant_data(
    metrics: VariantMetrics,
    rows: list[TaskResultRecord],
    categories: dict[str, str],
    loaded: LoadedPromptVariant | None,
    manifest_matches: bool,
    instructions_verified: bool,
    category: str,
    baseline_id: str | None,
    comparable: bool,
    cross_variant_comparable: bool,
    sanitize: ExcerptSanitizer,
    repo: PlaybookRepository,
    approval: dict[str, DelegationApprovalEvidence],
    matched_comparison: MatchedApprovalComparison | None,
) -> VariantReportData:
    manifest = loaded.manifest if loaded and manifest_matches else None
    hash_matches = loaded is not None and manifest_matches
    verified = loaded is not None and instructions_verified
    cache_write = sum(trace_count(row.trace_json, "cache_write_input_tokens") for row in rows)
    (
        input_breakdown_source,
        system_prompt_input_tokens,
        tool_schema_input_tokens,
        history_input_tokens,
    ) = aggregate_input_breakdown(rows)
    taxonomy, failures, successes, tools = summarize_traces(rows, categories, sanitize)
    strengths, weaknesses = [], []
    unresolved_categories = {
        name
        for name, evidence in approval.items()
        if evidence.denied_calls or evidence.trials_with_incomplete_evidence
    }
    unaffected_rows = [row for row in rows if categories[row.task_id] not in unresolved_categories]
    reference_rate = (
        sum(row.passed_one_shot for row in unaffected_rows) / len(unaffected_rows)
        if unaffected_rows
        else 0
    )
    for name, scores in metrics.by_category.items():
        if name in unresolved_categories:
            continue
        pass_rate = scores.one_shot_pass_rate
        label = f"{name}: {pass_rate:.1%} pass@1 across {scores.trials_total} trials"
        (strengths if pass_rate >= reference_rate and pass_rate > 0 else weaknesses).append(label)
    recommendations = []
    if unresolved_categories:
        recommendations.append(
            "Measure delegation with a verified, authorized benchmark delegate before "
            "drawing conclusions about prompt performance in the affected categories."
        )
    elif taxonomy:
        top = max(taxonomy, key=taxonomy.__getitem__)
        recommendations.append(f"Review {top} in the sampled traces before revising this variant.")
    if weaknesses:
        recommendations.append("Re-run the weakest task categories after changes to verify gains.")
    if baseline_id is not None and not comparable:
        recommendations.append("Run the same task and trial set as the baseline to measure deltas.")
    if not recommendations:
        recommendations.append("Repeat on additional trials before adopting the observed gains.")
    return VariantReportData(
        variant_id=metrics.variant_id,
        variant_sha256=metrics.variant_sha256,
        manifest_available=loaded is not None,
        manifest_hash_matches=hash_matches,
        instructions_verified=verified,
        category=category,
        version=manifest.version if manifest else None,
        description=sanitize.text(manifest.description, 1000) if manifest else None,
        target_dimensions=list(manifest.target_dimensions) if manifest else [],
        applied_techniques=[
            sanitize.text(item, 400) or "[redacted]" for item in manifest.applied_techniques
        ]
        if manifest
        else [],
        evidence_refs=[_resolve_evidence(ref, repo, sanitize) for ref in manifest.evidence_refs]
        if manifest
        else [],
        metrics=metrics,
        baseline_variant_id=baseline_id,
        baseline_comparable=comparable,
        cross_variant_comparable=cross_variant_comparable,
        token_breakdown=TokenBreakdown(
            input_tokens=metrics.input_tokens,
            input_breakdown_source=input_breakdown_source,
            system_prompt_input_tokens=system_prompt_input_tokens,
            tool_schema_input_tokens=tool_schema_input_tokens,
            history_input_tokens=history_input_tokens,
            uncached_input_tokens=max(
                0, metrics.input_tokens - metrics.cached_input_tokens - cache_write
            ),
            cached_input_tokens=metrics.cached_input_tokens,
            cache_write_input_tokens=cache_write,
            output_tokens=metrics.output_tokens,
            reasoning_output_tokens=metrics.reasoning_output_tokens,
            total_tokens=metrics.total_tokens,
            estimated_cost_usd=metrics.estimated_cost_usd,
            cost_per_success_usd=metrics.cost_per_success_usd,
            avg_tokens_per_trial=metrics.total_tokens / metrics.trials_total,
            static_prompt_estimated_tokens=(
                loaded.estimated_tokens if loaded and hash_matches else None
            ),
        ),
        failure_taxonomy=taxonomy,
        failure_excerpts=failures,
        success_excerpts=successes,
        tool_calls_by_name=tools,
        strengths=strengths,
        weaknesses=weaknesses,
        recommendations=recommendations,
        delegation_approval=approval,
        matched_approval_comparison=matched_comparison,
    )


class ReportGenerator:
    """Build and write a report for a persisted evaluation run."""

    def __init__(
        self,
        repo: PlaybookRepository,
        prompts_dir: Path,
        datasets_dir: Path,
        *,
        immutable_db: bool = False,
    ) -> None:
        self.repo = repo
        self.prompts_dir = prompts_dir
        self.datasets_dir = datasets_dir
        self.immutable_db = immutable_db

    def build(self, run_id: str = "latest", *, suite: str | None = None) -> RunReportBundle:
        """Load a run and aggregate its persisted trials."""
        _check_segment(run_id, "run ID")
        with self.repo.read_snapshot(immutable=self.immutable_db) as snapshot:
            return self._build(snapshot, run_id, suite)

    def _build(
        self, snapshot: PlaybookRepository, run_id: str, suite: str | None
    ) -> RunReportBundle:
        sanitize = ExcerptSanitizer()
        if run_id != "latest":
            _check_segment(run_id, "run ID", sanitize=sanitize)
        run = (
            snapshot.get_latest_eval_run() if run_id == "latest" else snapshot.get_eval_run(run_id)
        )
        if run is None:
            raise ReportError("No evaluation run found.")
        _check_segment(run.run_id, "run ID", sanitize=sanitize)
        if not _METRICS_SCHEMA_VERSION.fullmatch(run.metrics_schema_version):
            raise ReportError("Invalid metrics_schema_version.")
        rows = snapshot.list_task_results(run.run_id)
        if not rows:
            raise ReportError(f"Evaluation run {run.run_id} has no task results.")
        groups: dict[str, list[TaskResultRecord]] = defaultdict(list)
        for row in rows:
            _check_segment(row.variant_id, "variant ID", sanitize=sanitize)
            if not _SHA256_HEX.fullmatch(row.variant_sha256):
                raise ReportError("Invalid variant_sha256.")
            normalized_sha = row.variant_sha256.lower()
            normalized_row = (
                row
                if normalized_sha == row.variant_sha256
                else row.model_copy(update={"variant_sha256": normalized_sha})
            )
            validate_trial(
                normalized_row,
                sanitize=sanitize,
                metrics_schema_version=run.metrics_schema_version,
            )
            group = groups[normalized_row.variant_id]
            if group and normalized_row.variant_sha256 != group[0].variant_sha256:
                safe_task_id = sanitize.text(row.task_id, 120) or "[redacted]"
                raise ReportError(
                    f"Inconsistent prompt hash for run {row.run_id!r}, variant {row.variant_id!r}, "
                    f"task {safe_task_id!r}, trial {row.trial_index!r}."
                )
            group.append(normalized_row)

        all_trials_budget_aborted = all(row.status == "budget_aborted" for row in rows)
        warnings = []
        if run.status != "completed":
            description = "Results are partial."
            if not all_trials_budget_aborted:
                description += " Rankings are provisional."
            warnings.append(f"Run status is {run.status}. {description}")
        if run.provider == "mock":
            warnings.append("Mock provider. These results do not measure live model performance.")
        if run.metrics_schema_version != METRICS_SCHEMA_VERSION:
            warnings.append(
                f"Run metrics schema is {run.metrics_schema_version}. "
                f"Report aggregation uses {METRICS_SCHEMA_VERSION}."
            )

        config = run.config_json
        if not isfinite(run.estimated_cost_usd) or run.estimated_cost_usd < 0:
            raise ReportError(f"Invalid recorded cost for run {run.run_id!r}.")
        if run.total_tokens < 0:
            raise ReportError(f"Invalid recorded total_tokens for run {run.run_id!r}.")
        if run.runs_per_task < 1:
            raise ReportError(f"Invalid recorded runs_per_task for run {run.run_id!r}.")
        for row in rows:
            if not (0 <= row.trial_index < run.runs_per_task):
                raise ReportError("Recorded trial falls outside the planned task/trial range.")
        suite_version = config.get("suite_version")
        has_suite_sha = "suite_sha256" in config
        suite_sha256 = config.get("suite_sha256")
        judge_model = config.get("judge_model")
        for field, value, expected in (
            ("suite_version", suite_version, int),
            ("judge_model", judge_model, str),
        ):
            if value is not None and type(value) is not expected:
                raise ReportError(f"Invalid {field} in config for run {run.run_id!r}.")
        if has_suite_sha:
            if not isinstance(suite_sha256, str) or not _SHA256_HEX.fullmatch(suite_sha256):
                raise ReportError("Invalid suite_sha256.")
            suite_sha256 = suite_sha256.lower()
        planned_task_ids: set[str] | None = None
        planned_variant_order: list[str] | None = None
        planned_variant_ids: set[str] | None = None
        planned_runs_per_task: int | None = None
        if "plan" in config:
            raw_plan = config.get("plan")
            if not isinstance(raw_plan, dict):
                raise ReportError("Invalid plan.")
            raw_task_ids = raw_plan.get("task_ids")
            raw_plan_runs = raw_plan.get("runs_per_task")
            if (
                not isinstance(raw_task_ids, list)
                or not raw_task_ids
                or not all(isinstance(tid, str) and bool(tid.strip()) for tid in raw_task_ids)
                or type(raw_plan_runs) is not int
                or raw_plan_runs < 1
                or raw_plan_runs != run.runs_per_task
            ):
                raise ReportError("Invalid plan.")
            if "variant_ids" in raw_plan:
                raw_variant_ids = raw_plan.get("variant_ids")
                if (
                    not isinstance(raw_variant_ids, list)
                    or not raw_variant_ids
                    or not all(
                        isinstance(vid, str)
                        and _is_safe_segment(vid)
                        and not sanitize.has_sensitive_content(vid)
                        for vid in raw_variant_ids
                    )
                ):
                    raise ReportError("Invalid plan.")
                planned_variant_order = list(dict.fromkeys(raw_variant_ids))
                planned_variant_ids = set(planned_variant_order)
            planned_task_ids = set(raw_task_ids)
            planned_runs_per_task = raw_plan_runs
            for row in rows:
                if planned_variant_ids is not None and row.variant_id not in planned_variant_ids:
                    raise ReportError("Recorded variant is absent from the evaluation plan.")
                if row.task_id not in planned_task_ids or not (
                    0 <= row.trial_index < raw_plan_runs
                ):
                    raise ReportError("Recorded trial falls outside the planned task/trial range.")
        tasks: dict[str, BenchmarkTask] = {}
        suite_name = suite if suite is not None else run.suite_name
        safe_suite_name = sanitize.text(suite_name, 200) or "[redacted]"
        try:
            current = load_benchmark_suite(self.datasets_dir, suite_name)
        except PromptValidationError:
            warnings.append(
                f"Current suite {safe_suite_name!r} unavailable. Task categories may be unknown."
            )
        else:
            current_hash = hashlib.sha256(
                json.dumps(
                    current.model_dump(mode="json"), sort_keys=True, ensure_ascii=True
                ).encode()
            ).hexdigest()
            if current.version != suite_version or current_hash != suite_sha256:
                warnings.append(
                    f"Current suite {safe_suite_name!r} version or SHA-256 differs from the "
                    "recorded run. "
                    "Using persisted task facts where available."
                )
            else:
                tasks = {task.task_id: task for task in current.tasks}
        if tasks:
            if planned_task_ids is not None and not planned_task_ids.issubset(tasks):
                raise ReportError(
                    "Planned task_ids include tasks absent from the matched benchmark suite."
                )
            if any(row.task_id not in tasks for row in rows):
                raise ReportError("Recorded task_id is absent from the matched benchmark suite.")

        def warn_invalid(path: Path) -> None:
            safe_path_name = sanitize.text(path.name, 200) or "[redacted]"
            warnings.append(f"Current prompt manifest could not be loaded: {safe_path_name}.")

        try:
            manifests = load_all_variants(self.prompts_dir, on_invalid=warn_invalid)
        except PromptValidationError:
            manifests = {}
            warnings.append("Current prompt library could not be loaded.")
        has_recorded_hashes = "variant_hashes" in config
        raw_recorded_hashes = config.get("variant_hashes")
        recorded_hashes: dict[str, str] | None = None
        if has_recorded_hashes:
            if not isinstance(raw_recorded_hashes, dict) or not all(
                isinstance(key, str)
                and _is_safe_segment(key)
                and not sanitize.has_sensitive_content(key)
                and isinstance(value, str)
                and _SHA256_HEX.fullmatch(value) is not None
                for key, value in raw_recorded_hashes.items()
            ):
                raise ReportError("Invalid variant_hashes.")
            recorded_hashes = {key: value.lower() for key, value in raw_recorded_hashes.items()}
        if (
            planned_variant_ids is not None
            and recorded_hashes is not None
            and set(recorded_hashes) != planned_variant_ids
        ):
            raise ReportError("Disagreement between plan.variant_ids and variant_hashes.")
        if recorded_hashes is not None:
            for key, group in groups.items():
                if key not in recorded_hashes or recorded_hashes[key] != group[0].variant_sha256:
                    raise ReportError(
                        "Inconsistent prompt hash between run config and trials for "
                        f"run {run.run_id!r}, variant {key!r}."
                    )
        has_recorded_inst_hashes = "variant_instruction_hashes" in config
        raw_recorded_inst_hashes = config.get("variant_instruction_hashes")
        recorded_instruction_hashes: dict[str, str] | None = None
        if has_recorded_inst_hashes:
            if not isinstance(raw_recorded_inst_hashes, dict) or not all(
                isinstance(key, str)
                and _is_safe_segment(key)
                and not sanitize.has_sensitive_content(key)
                and isinstance(value, str)
                and _SHA256_HEX.fullmatch(value) is not None
                for key, value in raw_recorded_inst_hashes.items()
            ):
                raise ReportError("Invalid variant_instruction_hashes.")
            recorded_instruction_hashes = {
                key: value.lower() for key, value in raw_recorded_inst_hashes.items()
            }
            if planned_variant_ids is not None and (
                set(recorded_instruction_hashes) != planned_variant_ids
            ):
                raise ReportError(
                    "Disagreement between plan.variant_ids and variant_instruction_hashes."
                )
            if any(key not in recorded_instruction_hashes for key in groups):
                raise ReportError("Invalid variant_instruction_hashes.")
        order = (
            planned_variant_order
            if planned_variant_order is not None
            else list(recorded_hashes)
            if recorded_hashes is not None
            else []
        )
        # The original execution order determines which nonstandard baseline is chosen.
        ordered_ids = list(dict.fromkeys([*order, *groups]))
        recorded_categories = config.get("variant_categories")
        categories: dict[str, str] = {}
        manifest_matched_categories: dict[str, str] = {}
        for key in ordered_ids:
            loaded_variant = manifests.get(key)
            expected_sha = (
                groups[key][0].variant_sha256
                if key in groups
                else recorded_hashes.get(key)
                if recorded_hashes is not None
                else None
            )
            if loaded_variant is not None and loaded_variant.content_sha256.lower() == expected_sha:
                categories[key] = loaded_variant.manifest.category
                manifest_matched_categories[key] = loaded_variant.manifest.category
            elif key.startswith("baseline_"):
                categories[key] = "baseline"
            else:
                categories[key] = "unknown"
        if isinstance(recorded_categories, dict):
            for key, value in recorded_categories.items():
                if key in manifest_matched_categories:
                    if value != manifest_matched_categories[key]:
                        raise ReportError(
                            "Conflicting variant_categories entry for hash-matched prompt manifest."
                        )
                elif key in categories and value in ("baseline", "ablation", "composite"):
                    categories[key] = value
        baseline_id = (
            "baseline_standard_v1"
            if "baseline_standard_v1" in ordered_ids
            else next((key for key in ordered_ids if categories[key] == "baseline"), None)
        )
        missing_variants = [key for key in ordered_ids if key not in groups]
        if missing_variants:
            warnings.append(f"{len(missing_variants)} planned variant(s) have no persisted trials.")
        if baseline_id is None:
            warnings.append("No baseline variant in this run. Baseline deltas are unavailable.")
        try:
            prices = prices_from_run_config(config, role="runner")
        except ConfigError:
            raise ReportError(f"Invalid historical model prices for run {run.run_id!r}.") from None
        if run.model not in prices or not all(
            isfinite(rate) and rate >= 0 for rate in prices[run.model]
        ):
            raise ReportError(f"Invalid historical model prices for run {run.run_id!r}.")
        merged_task_metadata = _merge_task_metadata(
            rows, tasks, run_id=run.run_id, sanitize=sanitize
        )
        task_metadata = {
            key: {row.task_id: merged_task_metadata[row.task_id] for row in group}
            for key, group in groups.items()
        }
        missing = {
            task_id
            for metadata in task_metadata.values()
            for task_id, facts in metadata.items()
            if facts.category == "unknown"
        }
        if missing:
            warnings.append(
                f"Category is unknown for {len(missing)} recorded task ID(s) "
                "without usable historical metadata."
            )
        task_categories = {task_id: meta.category for task_id, meta in merged_task_metadata.items()}
        delegation_tasks = {
            task_id
            for task_id, meta in merged_task_metadata.items()
            if "delegate" in (meta.expected_tools or ())
        }
        approval = delegation_approval_by_category(rows, task_categories, delegation_tasks)
        affected_categories = set(approval)
        excluded = sorted(
            name
            for name, evidence in approval.items()
            if name != "unknown" and evidence.trials_all_calls_denied == evidence.trials
        )
        full_matrix_outputs = (
            "full-matrix rankings and frontier"
            if excluded
            else "rankings, frontier, and recommendations"
        )
        for name, evidence in sorted(approval.items()):
            scope = (
                "Every recorded trial in this category had only confirmed approval-denied "
                "delegation calls. Excluded from the scoped comparison and recommendations."
                if name in excluded
                else "Evidence varies or is incomplete across trials. Category retained in the "
                "comparison cohort. Prompt effects on delegation remain unresolved."
            )
            warnings.append(
                f"{name}: {evidence.denied_calls} explicit delegation approval denials across "
                f"{evidence.trials_with_denial}/{evidence.trials} recorded trials. {scope}"
            )
        scoped_groups = (
            {
                key: [row for row in group if task_categories[row.task_id] not in excluded]
                for key, group in groups.items()
            }
            if excluded
            else {}
        )
        scoped_baseline = scoped_groups.get(baseline_id, []) if baseline_id is not None else []
        remaining = [row for group in scoped_groups.values() for row in group] if excluded else rows
        limitation = (
            DelegationApprovalLimitation(
                categories=approval,
                excluded_categories=excluded,
                remaining_trials=len(remaining),
                remaining_passes=sum(row.passed_one_shot for row in remaining),
            )
            if approval
            else None
        )
        trial_keys = {
            key: {(row.task_id, row.trial_index) for row in group} for key, group in groups.items()
        }
        if (
            run.status == "completed"
            and planned_task_ids is not None
            and planned_runs_per_task is not None
        ):
            expected_trial_count = len(planned_task_ids) * planned_runs_per_task
            required_variants = (
                planned_variant_ids if planned_variant_ids is not None else set(ordered_ids)
            )
            if any(
                len(trial_keys.get(vid, ())) != expected_trial_count for vid in required_variants
            ):
                raise ReportError("Completed run does not cover all planned tasks and trials.")
        baseline = (
            aggregate_variant_metrics(
                groups[baseline_id], task_metadata[baseline_id], run.model, prices=prices
            )
            if baseline_id in groups
            else None
        )
        if all_trials_budget_aborted:
            cohort = set()
            warnings.append(
                "All recorded trials were interrupted by the budget guard. "
                "Rankings, frontier, and recommendations are unavailable."
            )
        elif baseline_id in trial_keys:
            baseline_keys = trial_keys[baseline_id]
            cohort = {key for key, keys in trial_keys.items() if keys == baseline_keys}
        elif all(keys == trial_keys[rows[0].variant_id] for keys in trial_keys.values()):
            cohort = set(groups)
        else:
            cohort = set()
            warnings.append(
                "Variants cover different (task_id, trial_index) sets; "
                f"{full_matrix_outputs} are omitted."
            )
        variants = []
        scoped_metrics: list[VariantMetrics] = []
        verifications: dict[str, _VariantVerification] = {}
        for key in ordered_ids:
            if key not in groups:
                continue
            group = groups[key]
            comparable = baseline is not None and key in cohort
            if baseline is not None and not comparable and not all_trials_budget_aborted:
                warnings.append(
                    f"{key}: baseline_comparable=False. Trial set differs from {baseline_id}; "
                    f"excluded from {full_matrix_outputs}."
                )
            metrics = aggregate_variant_metrics(
                group,
                task_metadata[key],
                run.model,
                baseline if comparable else None,
                baseline_results=(
                    groups[baseline_id] if comparable and baseline_id in groups else None
                ),
                prices=prices,
            )
            if metrics.tool_call_accuracy is None:
                warnings.append(
                    f"{key}: tool_call_accuracy is unavailable because zero-call expected_tools "
                    "evidence is missing."
                )
            if metrics.tool_selection_accuracy is None:
                warnings.append(
                    f"{key}: tool_selection_accuracy is unavailable because persisted "
                    "tool-selection evidence is incomplete."
                )
            if metrics.argument_validity_rate is None:
                warnings.append(
                    f"{key}: argument_validity_rate is unavailable because persisted "
                    "argument-validity evidence is incomplete."
                )
            loaded = manifests.get(key)
            verification = _verify_variant_manifest(
                key,
                run.provider,
                metrics.variant_sha256,
                loaded,
                recorded_instruction_hashes.get(key)
                if recorded_instruction_hashes is not None
                else None,
            )
            verifications[key] = verification
            if verification.warning is not None:
                warnings.append(verification.warning)
            matched_comparison = matched_approval_comparison(
                scoped_groups.get(key, []), scoped_baseline
            )
            if matched_comparison is not None:
                scoped_metrics.append(
                    aggregate_variant_metrics(
                        scoped_groups[key], task_metadata[key], run.model, prices=prices
                    )
                )
            variants.append(
                _variant_data(
                    metrics,
                    group,
                    {task: meta.category for task, meta in task_metadata[key].items()},
                    loaded,
                    verification.manifest_matches,
                    verification.instructions_verified,
                    categories[key],
                    baseline_id,
                    comparable,
                    key in cohort,
                    sanitize,
                    snapshot,
                    delegation_approval_by_category(
                        group,
                        task_categories,
                        delegation_tasks,
                        affected_categories=affected_categories,
                    )
                    if approval
                    else {},
                    matched_comparison,
                )
            )

        runner_tokens = sum(variant.metrics.total_tokens for variant in variants)
        judge_tokens = sum(
            trace_count(usage, "input_tokens") + trace_count(usage, "output_tokens")
            for row in rows
            if (usage := row.trace_json.get("judge_usage")) is not None
        )
        if runner_tokens + judge_tokens != run.total_tokens:
            warnings.append(
                "Recorded run usage differs from the sum of persisted runner and judge trials."
            )
        metric_list = [variant.metrics for variant in variants if variant.cross_variant_comparable]
        frontier = pareto_entries(metric_list)
        rankings: dict[str, list[str]] = {}
        for field in ("one_shot_pass_rate", "token_savings_pct", "accuracy_per_1k_tokens"):
            values = [
                (value, item.variant_id)
                for item in metric_list
                if (value := getattr(item, field)) is not None
            ]
            rankings[field] = [
                key for _, key in sorted(values, key=lambda item: (-item[0], item[1]))
            ]
        recommendations = (
            scenario_recommendations(scoped_metrics, pareto_entries(scoped_metrics))
            if excluded
            else scenario_recommendations(metric_list, frontier)
        )
        return RunReportBundle(
            generated_at=utc_now_iso(),
            run_id=run.run_id,
            provider=sanitize.text(run.provider, 200) or "[redacted]",
            model=sanitize.text(run.model, 200) or "[redacted]",
            judge_model=sanitize.text(judge_model, 200) if judge_model is not None else None,
            suite_name=sanitize.text(run.suite_name, 200) or "[redacted]",
            suite_version=suite_version,
            suite_sha256=suite_sha256,
            metrics_schema_version=run.metrics_schema_version,
            status=run.status,
            runs_per_task=run.runs_per_task,
            total_tokens=run.total_tokens,
            runner_total_tokens=runner_tokens,
            judge_total_tokens=judge_tokens,
            estimated_cost_usd=run.estimated_cost_usd,
            warnings=[sanitize.text(item, 400) or "[redacted]" for item in warnings],
            baseline_variant_id=baseline_id,
            variants=variants,
            rankings=rankings,
            ablation_effects=[
                ablation_effect(item) for item in variants if item.category == "ablation"
            ],
            pareto_frontier=frontier,
            recommendations=recommendations,
            delegation_approval_limitation=limitation,
            recommendation_basis=(
                "matched_after_approval_exclusions" if excluded else "full_observed_matrix"
            ),
            recommended_playbook=_recommended_playbook(
                recommendations,
                variants,
                manifests,
                verifications,
                sanitize,
                self.prompts_dir,
            ),
        )

    def write(self, bundle: RunReportBundle, output_dir: Path) -> GeneratedReportPaths:
        """Publish a complete report through one rename or directory exchange."""
        _check_segment(bundle.run_id, "run ID")
        run_dir = output_dir / bundle.run_id
        variants_dir = run_dir / "variants"
        for directory in (output_dir, run_dir):
            if directory.is_symlink():
                raise ReportError("Report directory is a symbolic link.")
            if directory.exists() and not directory.is_dir():
                raise ReportError("Report directory path is occupied.")
        if run_dir.exists():
            _validate_report_directory(run_dir, bundle.run_id)
        paths = GeneratedReportPaths(
            run_dir=run_dir,
            summary_path=run_dir / "summary.md",
            metrics_json_path=run_dir / "metrics.json",
            variant_paths={
                item.variant_id: variants_dir / f"{item.variant_id}.md" for item in bundle.variants
            },
        )
        if len({key.casefold() for key in paths.variant_paths}) != len(bundle.variants):
            raise ReportError("Variant IDs collide as filenames.")
        for key in paths.variant_paths:
            _check_segment(key, "variant ID")
        documents = {
            paths.metrics_json_path: json.dumps(
                bundle.model_dump(mode="json"),
                indent=2,
                sort_keys=True,
                allow_nan=False,
                ensure_ascii=False,
            )
            + "\n",
            **{
                paths.variant_paths[item.variant_id]: render_variant(bundle, item)
                for item in bundle.variants
            },
            paths.summary_path: render_summary(bundle),
        }
        output_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = Path(mkdtemp(prefix=".report-", dir=output_dir))
        staged_run = staging_dir / "run"
        try:
            (staged_run / "variants").mkdir(parents=True)
            for path, document in documents.items():
                (staged_run / path.relative_to(run_dir)).write_text(document, encoding="utf-8")
            if run_dir.exists():
                if run_dir.is_symlink():
                    raise ReportError("Report directory is a symbolic link.")
                _validate_report_directory(run_dir, bundle.run_id)
                _exchange_report_directories(staged_run, run_dir)
            else:
                staged_run.rename(run_dir)
        finally:
            shutil.rmtree(staging_dir)
        return paths

    def generate(
        self,
        run_id: str = "latest",
        output_dir: Path = Path("reports"),
        *,
        suite: str | None = None,
    ) -> GeneratedReportPaths:
        """Build and publish all reports for one run."""
        return self.write(self.build(run_id, suite=suite), output_dir)
