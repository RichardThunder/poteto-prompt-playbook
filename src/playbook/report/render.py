"""Render report contracts as portable Markdown."""

import html
import re
from collections.abc import Iterable, Sequence
from urllib.parse import quote

from playbook.report.models import (
    PlaybookTemplate,
    ResolvedEvidenceRef,
    RunReportBundle,
    TokenBreakdown,
    VariantReportData,
)

_NA = "N/A"


def _cell(value: object) -> str:
    if value is None:
        return _NA
    if isinstance(value, ResolvedEvidenceRef):
        if value.url is None:
            return _NA
        label = _cell(value.title or value.url)
        destination = quote(value.url, safe=":/?&=#%+;,@!$'*~-._[]")
        return f"[{label}]({html.escape(destination, quote=False)})"
    text = html.escape(str(value), quote=False)
    text = re.sub(r"([\\|`*_\[\]~])", r"\\\1", text)
    return "<br>".join(text.splitlines())


def _table(headers: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    def line(cells: Sequence[object]) -> str:
        return "| " + " | ".join(map(_cell, cells)) + " |"

    return "\n".join((line(headers), line(["---"] * len(headers)), *(line(row) for row in rows)))


def _number(value: int | float | None) -> str:
    if value is None:
        return _NA
    return f"{value:,}" if isinstance(value, int) else f"{value:,.6f}"


def _pct(value: float | None) -> str:
    return _NA if value is None else f"{value:.1%}"


def _pp(value: float | None) -> str:
    return _NA if value is None else f"{value * 100:+.1f} pp"


def _savings(value: float | None) -> str:
    return _NA if value is None else f"{value:+.1f}%"


def _items(values: Iterable[str]) -> str:
    return "\n".join(f"- {_cell(value)}" for value in values) or "- N/A"


def _warnings(bundle: RunReportBundle) -> str:
    return _items(bundle.warnings) if bundle.warnings else "None."


def _approval_comparisons(bundle: RunReportBundle, variants: Sequence[VariantReportData]) -> str:
    limitation = bundle.delegation_approval_limitation
    if limitation is None or not limitation.excluded_categories:
        return ""
    scope = ", ".join(_cell(category) for category in limitation.excluded_categories)
    return "\n\n".join(
        (
            "## 审批限制下的配对对比 / Matched comparison after approval exclusions",
            f"Excluded categories: {scope}. The remaining observed matrix has "
            f"{limitation.remaining_passes:,}/{limitation.remaining_trials:,} passes. "
            "Each comparison uses identical recorded task and trial pairs for the variant "
            "and baseline. These results apply to the retained tasks under the recorded "
            "configuration. Variant metrics, rankings, ablations and the frontier still "
            "describe the full observed matrix.",
            _table(
                (
                    "Variant",
                    "Passes / trials",
                    "Baseline passes / trials",
                    "Pass@1",
                    "Baseline pass@1",
                    "Δ pass@1",
                    "Runner tokens",
                    "Baseline runner tokens",
                    "Δ runner tokens",
                    "Δ runner tokens %",
                ),
                (
                    (variant.variant_id, *([_NA] * 9))
                    if m is None
                    else (
                        variant.variant_id,
                        f"{m.passes}/{m.trials}",
                        f"{m.baseline_passes}/{m.trials}",
                        _pct(m.pass_rate),
                        _pct(m.baseline_pass_rate),
                        _pp(m.pass_rate_delta),
                        f"{m.runner_tokens:,}",
                        f"{m.baseline_runner_tokens:,}",
                        f"{m.runner_token_delta:+,}",
                        f"{m.runner_token_delta_pct:+.2f}%"
                        if m.runner_token_delta_pct is not None
                        else _NA,
                    )
                    for variant in variants
                    for m in (variant.matched_approval_comparison,)
                ),
            ),
        )
    )


def _code_fence(text: str) -> str:
    runs = [len(match.group(0)) for match in re.finditer(r"`+", text)]
    fence = "`" * max(3, (max(runs) + 1) if runs else 3)
    return f"{fence}text\n{text.rstrip()}\n{fence}"


def _render_playbook_section(template: PlaybookTemplate | None) -> str:
    if template is None:
        return _NA
    variant_link = f"[{_cell(template.variant_id)}](variants/{quote(template.variant_id)}.md)"
    if not template.manifest_hash_matches or not template.instructions_verified:
        reason = template.omission_reason or (
            "Local prompt manifest is missing or its hash differs from the recorded run, "
            "so the local template is omitted."
            if not template.manifest_hash_matches
            else "Evaluated prompt instructions could not be verified, so the local "
            "template is omitted."
        )
        return (
            f"Recommended variant ({template.scenario}): {variant_link} "
            f"(SHA-256 `{template.variant_sha256[:12]}`). {reason}"
        )
    metadata = _table(
        ("Field", "Value"),
        (
            ("Scenario", template.scenario),
            ("Variant", template.variant_id),
            ("Variant SHA-256", template.variant_sha256),
            ("Manifest path", template.manifest_path),
            ("Template path", template.template_path),
            ("Static prefix path", template.static_prefix_path),
        ),
    )
    if template.rendered_prompt is None:
        reason = (
            template.omission_reason
            or "Omitted because the local prompt template or static prefix contains "
            "credential-like content."
        )
        return "\n\n".join(
            (
                f"Matched version for {variant_link} (SHA-256 `{template.variant_sha256}`). "
                f"{reason}",
                metadata,
            )
        )
    return "\n\n".join(
        (
            f"Matched version for {variant_link}. Verify SHA-256 `{template.variant_sha256}` "
            f"or run `playbook eval --variants {template.variant_id}`.",
            metadata,
            _code_fence(template.rendered_prompt),
        )
    )


def render_summary(bundle: RunReportBundle) -> str:
    """Render a comparison of the observed variants and their tradeoffs."""
    frontier_status = {item.variant_id: item.is_pareto_optimal for item in bundle.pareto_frontier}
    return (
        "\n\n".join(
            (
                f"# 跨方案对比 / Run summary — {_cell(bundle.run_id)}",
                "## 运行信息 / Run metadata",
                _table(
                    ("Field", "Value"),
                    (
                        ("Provider", bundle.provider),
                        ("Model", bundle.model),
                        ("Judge", bundle.judge_model),
                        ("Status", bundle.status),
                        ("Suite", bundle.suite_name),
                        ("Suite version", bundle.suite_version),
                        ("Suite SHA-256", bundle.suite_sha256),
                        ("Metrics schema", bundle.metrics_schema_version),
                        ("Report schema", bundle.report_schema_version),
                        ("Generated at", bundle.generated_at),
                        ("Trials per task", bundle.runs_per_task),
                        ("Baseline", bundle.baseline_variant_id),
                        ("Recorded total tokens", bundle.total_tokens),
                        ("Persisted runner tokens", bundle.runner_total_tokens),
                        ("Persisted judge tokens", bundle.judge_total_tokens),
                        ("Recorded run cost (USD)", _number(bundle.estimated_cost_usd)),
                    ),
                ),
                "## 注意事项 / Warnings",
                _warnings(bundle),
                "## 总览 / Variant comparison",
                _table(
                    (
                        "Variant",
                        "Trials",
                        "Pass@1",
                        "Δ pass@1",
                        "Tool accuracy",
                        "Error rate",
                        "Intent",
                        "Judge coverage",
                        "Runner tokens",
                        "Token savings",
                        "Runner USD",
                        "Passes / 1k tokens",
                        "Comparable",
                        "On frontier",
                    ),
                    (
                        (
                            item.variant_id,
                            m.trials_total,
                            _pct(m.one_shot_pass_rate),
                            _pp(m.delta_vs_baseline.get("one_shot_pass_rate")),
                            _pct(m.tool_call_accuracy),
                            _pct(m.error_rate),
                            _pct(m.intent_fulfillment_rate),
                            _pct(m.judge_coverage_rate),
                            m.total_tokens,
                            _savings(m.token_savings_pct),
                            _number(m.estimated_cost_usd),
                            _number(m.accuracy_per_1k_tokens),
                            item.cross_variant_comparable,
                            frontier_status.get(item.variant_id),
                        )
                        for item in bundle.variants
                        for m in (item.metrics,)
                    ),
                ),
                "\n".join(
                    f"- [{item.variant_id}](variants/{item.variant_id}.md)"
                    for item in bundle.variants
                ),
                _approval_comparisons(bundle, bundle.variants),
                "## 排名 / Rankings",
                _table(
                    ("Metric", "Descending order"),
                    ((name, ", ".join(ids) or _NA) for name, ids in bundle.rankings.items()),
                ),
                "## 消融边际影响 / Ablation marginal impact",
                _table(
                    (
                        "Variant",
                        "Dimensions",
                        "Comparable",
                        "Δ pass@1",
                        "Δ tool accuracy",
                        "Δ error rate",
                        "Δ intent",
                        "Token savings",
                        "Δ USD",
                        "Δ passes / 1k tokens",
                    ),
                    (
                        (
                            item.variant_id,
                            ", ".join(item.dimension_codes) or _NA,
                            item.baseline_comparable,
                            _pp(item.delta_pass_rate),
                            _pp(item.delta_tool_accuracy),
                            _pp(item.delta_error_rate),
                            _pp(item.delta_intent_rate),
                            _savings(item.token_savings_pct),
                            _number(item.delta_cost_usd),
                            _number(item.delta_accuracy_per_1k_tokens),
                        )
                        for item in bundle.ablation_effects
                    ),
                )
                if bundle.ablation_effects
                else _NA,
                "## 帕累托前沿 / Pareto frontier",
                "The frontier maximizes observed pass@1 and minimizes runner tokens. "
                "Identical points share frontier status.",
                _table(
                    ("Variant", "Pass@1", "Tokens", "Runner USD", "On frontier"),
                    (
                        (
                            item.variant_id,
                            _pct(item.one_shot_pass_rate),
                            item.total_tokens,
                            _number(item.estimated_cost_usd),
                            item.is_pareto_optimal,
                        )
                        for item in bundle.pareto_frontier
                    ),
                )
                if bundle.pareto_frontier
                else _NA,
                "## 场景选型 / Scenario recommendations",
                (
                    "Recommendations use the matched trials after approval exclusions above."
                    if bundle.recommendation_basis == "matched_after_approval_exclusions"
                    else ""
                ),
                _table(
                    ("Scenario", "Variant", "Rationale", "Pass@1", "Tokens", "Runner USD"),
                    (
                        (
                            item.scenario,
                            item.variant_id,
                            item.rationale,
                            _pct(item.key_metrics["one_shot_pass_rate"]),
                            item.key_metrics["total_tokens"],
                            _number(item.key_metrics["estimated_cost_usd"]),
                        )
                        for item in bundle.recommendations
                    ),
                )
                if bundle.recommendations
                else _NA,
                "## 可复用提示词模板 / Reusable Prompt Playbook template",
                _render_playbook_section(bundle.recommended_playbook),
            )
        )
        + "\n"
    )


def _tool_order(item: tuple[str, int]) -> tuple[int, str]:
    return -item[1], item[0]


def _token_breakdown_rows(
    breakdown: TokenBreakdown, *, provider: str
) -> tuple[tuple[str, str, str], ...]:
    raw_basis = "estimated" if provider == "mock" else "measured"

    def component_basis(value: int | None) -> str:
        return breakdown.input_breakdown_source if value is not None else "unavailable"

    return (
        ("input_tokens", _number(breakdown.input_tokens), raw_basis),
        (
            "system_prompt_input_tokens",
            _number(breakdown.system_prompt_input_tokens),
            component_basis(breakdown.system_prompt_input_tokens),
        ),
        (
            "tool_schema_input_tokens",
            _number(breakdown.tool_schema_input_tokens),
            component_basis(breakdown.tool_schema_input_tokens),
        ),
        (
            "history_input_tokens",
            _number(breakdown.history_input_tokens),
            component_basis(breakdown.history_input_tokens),
        ),
        ("uncached_input_tokens", _number(breakdown.uncached_input_tokens), "derived"),
        ("cached_input_tokens", _number(breakdown.cached_input_tokens), raw_basis),
        ("cache_write_input_tokens", _number(breakdown.cache_write_input_tokens), raw_basis),
        ("output_tokens", _number(breakdown.output_tokens), raw_basis),
        ("reasoning_output_tokens", _number(breakdown.reasoning_output_tokens), raw_basis),
        ("total_tokens", _number(breakdown.total_tokens), "derived"),
        ("estimated_cost_usd", _number(breakdown.estimated_cost_usd), "estimated"),
        (
            "cost_per_success_usd",
            _number(breakdown.cost_per_success_usd),
            "estimated" if breakdown.cost_per_success_usd is not None else "unavailable",
        ),
        ("avg_tokens_per_trial", _number(breakdown.avg_tokens_per_trial), "derived"),
        (
            "static_prompt_estimated_tokens",
            _number(breakdown.static_prompt_estimated_tokens),
            "estimated" if breakdown.static_prompt_estimated_tokens is not None else "unavailable",
        ),
    )


def render_variant(bundle: RunReportBundle, variant: VariantReportData) -> str:
    """Render detailed metrics, evidence references and sanitized trace examples."""
    metrics = variant.metrics
    scalar_metrics = metrics.model_dump(
        exclude={"variant_id", "variant_sha256", "by_category", "delta_vs_baseline"}
    )
    return (
        "\n\n".join(
            (
                f"# 单方案详评 / Variant report — {_cell(variant.variant_id)}",
                "## 设计与证据 / Design and evidence",
                _table(
                    ("Field", "Value"),
                    (
                        ("Run", bundle.run_id),
                        ("Provider", bundle.provider),
                        ("Status", bundle.status),
                        ("Variant SHA-256", variant.variant_sha256),
                        ("Category", variant.category),
                        ("Version", variant.version),
                        ("Description", variant.description),
                        ("Current manifest available", variant.manifest_available),
                        ("Current manifest hash matches", variant.manifest_hash_matches),
                        ("Evaluated instructions verified", variant.instructions_verified),
                        ("Dimensions", ", ".join(variant.target_dimensions) or _NA),
                        ("Techniques", ", ".join(variant.applied_techniques) or _NA),
                    ),
                ),
                _table(
                    ("Evidence kind", "Reference ID", "Manifest note", "Source URL"),
                    ((ref.source_kind, ref.ref_id, ref.note, ref) for ref in variant.evidence_refs),
                )
                if variant.evidence_refs
                else "Evidence references: N/A",
                "## 注意事项 / Warnings",
                _warnings(bundle),
                "## 指标与基线差值 / Metrics and baseline deltas",
                _table(
                    ("Baseline", "Baseline comparable", "Cross-variant comparable"),
                    (
                        (
                            variant.baseline_variant_id,
                            variant.baseline_comparable,
                            variant.cross_variant_comparable,
                        ),
                    ),
                ),
                _table(
                    ("Metric", "Value", "Δ vs baseline"),
                    (
                        (
                            name,
                            _savings(value) if name == "token_savings_pct" else _number(value),
                            _number(metrics.delta_vs_baseline.get(name)),
                        )
                        for name, value in scalar_metrics.items()
                    ),
                ),
                "## 分类表现 / Performance by task category",
                _table(
                    (
                        "Category",
                        "Trials",
                        "Pass@1",
                        "Tool accuracy",
                        "Error rate",
                        "Intent",
                        "Judge coverage",
                        "Tokens",
                        "Delegation approval evidence",
                    ),
                    (
                        (
                            name,
                            m.trials_total,
                            _pct(m.one_shot_pass_rate),
                            _pct(m.tool_call_accuracy),
                            _pct(m.error_rate),
                            _pct(m.intent_fulfillment_rate),
                            _pct(m.judge_coverage_rate),
                            m.total_tokens,
                            (
                                f"{evidence.denied_calls} denied calls across "
                                f"{evidence.trials_with_denial}/{evidence.trials} trials. "
                                f"{evidence.trials_all_calls_denied} fully denied trials, "
                                f"{evidence.other_completed_calls} other call outcomes, "
                                f"{evidence.trials_with_incomplete_evidence} trials with "
                                "incomplete evidence."
                                if (evidence := variant.delegation_approval.get(name)) is not None
                                else _NA
                            ),
                        )
                        for name, m in metrics.by_category.items()
                    ),
                ),
                "### 优势 / Strengths",
                _items(variant.strengths),
                "### 薄弱场景 / Weaknesses",
                _items(variant.weaknesses),
                _approval_comparisons(bundle, [variant]),
                "## Token 与成本 / Token and cost breakdown",
                _table(
                    ("Metric", "Value", "Basis"),
                    _token_breakdown_rows(variant.token_breakdown, provider=bundle.provider),
                ),
                "Input component counts (system prompt, tool schema, and history) are summed "
                "across all trials when recorded for every trial (`measured` or `estimated`); "
                "missing components in historical or opaque-harness runs appear as `N/A` "
                "(`unavailable`). `static_prompt_estimated_tokens` is estimated from the "
                "matching local prompt render. Reasoning tokens are included in output totals.",
                "## 工具调用热区 / Tool call frequency",
                _table(
                    ("Tool", "Calls"),
                    sorted(variant.tool_calls_by_name.items(), key=_tool_order),
                )
                if variant.tool_calls_by_name
                else _NA,
                "## 失败归因 / Failure taxonomy",
                _table(("Category", "Trials"), sorted(variant.failure_taxonomy.items()))
                if variant.failure_taxonomy
                else _NA,
                "### 代表性失败 / Representative failure excerpts",
                _table(
                    (
                        "Task",
                        "Category",
                        "Trial",
                        "Status",
                        "Failure modes",
                        "Error",
                        "Failed assertions",
                        "Tools",
                        "Judge status",
                        "Judge error",
                        "Output excerpt",
                    ),
                    (
                        (
                            item.task_id,
                            item.category,
                            item.trial_index,
                            item.status,
                            ", ".join(item.failure_categories),
                            item.error_message,
                            "\n".join(item.failed_assertions) or _NA,
                            ", ".join(
                                f"{tool} x{count}"
                                for tool, count in item.tool_calls_summary.items()
                            )
                            or _NA,
                            item.judge_status,
                            item.judge_error,
                            item.output_excerpt,
                        )
                        for item in variant.failure_excerpts
                    ),
                )
                if variant.failure_excerpts
                else _NA,
                "### 代表性成功 / Representative success excerpts",
                _table(
                    (
                        "Task",
                        "Category",
                        "Trial",
                        "Turns",
                        "Tokens",
                        "Latency (ms)",
                        "Tools",
                        "Judge status",
                        "Intent",
                        "Output excerpt",
                    ),
                    (
                        (
                            item.task_id,
                            item.category,
                            item.trial_index,
                            item.turns,
                            _number(item.total_tokens),
                            _number(item.latency_ms),
                            ", ".join(
                                f"{tool} x{count}"
                                for tool, count in item.tool_calls_summary.items()
                            )
                            or _NA,
                            item.judge_status,
                            _pct(item.intent_score),
                            item.output_excerpt,
                        )
                        for item in variant.success_excerpts
                    ),
                )
                if variant.success_excerpts
                else _NA,
                "## 改进建议 / Recommendations",
                _items(variant.recommendations),
            )
        )
        + "\n"
    )
