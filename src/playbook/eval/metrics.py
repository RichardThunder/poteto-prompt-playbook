"""Budget estimates and versioned trial aggregation."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from statistics import fmean, pvariance
from typing import Any, Literal, Protocol

from pydantic import TypeAdapter, ValidationError

from playbook.config import Settings
from playbook.eval.models import CategoryMetrics, DryRunPlan, EvalProvider, VariantMetrics
from playbook.eval.runners import (
    api_first_request_input_tokens,
    codex_first_request_input_tokens,
    estimate_tokens,
    mock_input_breakdown,
)
from playbook.exceptions import ConfigError, PromptValidationError
from playbook.prompts.datasets import BenchmarkSuite
from playbook.prompts.models import LoadedPromptVariant
from playbook.storage.models import TaskResultRecord

_MILLION = Decimal(1_000_000)

# Standard USD per million uncached input, cached input, and output tokens.
STANDARD_MODEL_PRICES: Mapping[str, tuple[float, float, float]] = {
    "gpt-5.4": (2.50, 0.25, 15.00),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "mock": (0.0, 0.0, 0.0),
}


def price_tuple_decimal(
    model: str, prices: Mapping[str, tuple[float, float, float]] = STANDARD_MODEL_PRICES
) -> tuple[Decimal, Decimal, Decimal]:
    """Return exact Decimal USD-per-million rates for a model."""
    if model not in prices:
        raise ConfigError(f"Configure standard token prices for model {model!r}.")
    normal, cached, output = prices[model]
    return Decimal(str(normal)), Decimal(str(cached)), Decimal(str(output))


def estimate_cost_decimal(
    model: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    *,
    prices: Mapping[str, tuple[float, float, float]] = STANDARD_MODEL_PRICES,
) -> Decimal:
    """Compute exact Decimal billed usage without floating-point drift."""
    normal, cached, output = price_tuple_decimal(model, prices)
    return (
        Decimal(input_tokens - cached_input_tokens) * normal
        + Decimal(cached_input_tokens) * cached
        + Decimal(output_tokens) * output
    ) / _MILLION


def prices_from_run_config(
    config_json: Mapping[str, Any],
    *,
    role: Literal["runner", "judge"] = "runner",
) -> dict[str, tuple[float, float, float]]:
    """Load recorded role-specific prices, falling back to legacy effective_prices or standard."""
    merged: dict[str, tuple[float, float, float]] = {}
    has_recorded = False
    if "effective_prices" in config_json:
        has_recorded = True
        try:
            merged.update(
                TypeAdapter(dict[str, tuple[float, float, float]]).validate_python(
                    config_json["effective_prices"]
                )
            )
        except ValidationError:
            raise ConfigError("Run contains invalid effective model prices.") from None
    role_prices = config_json.get("effective_role_prices")
    if role_prices is not None:
        if not isinstance(role_prices, Mapping):
            raise ConfigError("Run contains invalid effective role prices.")
        if (entry := role_prices.get(role)) is not None:
            if not isinstance(entry, Mapping) or not isinstance(entry.get("model"), str):
                raise ConfigError("Run contains invalid effective role prices.")
            try:
                rate = TypeAdapter(tuple[float, float, float]).validate_python(entry.get("prices"))
            except ValidationError:
                raise ConfigError("Run contains invalid effective role prices.") from None
            has_recorded = True
            merged[entry["model"]] = rate
    return merged if has_recorded else dict(STANDARD_MODEL_PRICES)


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    *,
    prices: Mapping[str, tuple[float, float, float]] = STANDARD_MODEL_PRICES,
) -> float:
    """Estimate billed usage without charging cached or reasoning subsets twice."""
    return float(
        estimate_cost_decimal(
            model, input_tokens, cached_input_tokens, output_tokens, prices=prices
        )
    )


def build_dry_run_plan(
    settings: Settings,
    suite: BenchmarkSuite,
    variants: Mapping[str, LoadedPromptVariant],
    provider: EvalProvider,
    runs_per_task: int,
    *,
    live_judge: bool = False,
    runner_prices: Mapping[str, tuple[float, float, float]] | None = None,
    judge_model: str | None = None,
    judge_prices: Mapping[str, tuple[float, float, float]] | None = None,
) -> DryRunPlan:
    """Estimate model input and output across the full trial matrix."""
    if not variants or not suite.tasks or runs_per_task < 1:
        raise PromptValidationError("Evaluation requires a variant, a task and at least one trial.")
    model = "mock" if provider == "mock" else settings.openai_model
    effective_judge_model = judge_model or settings.judge_model
    resolved_runner_prices = (
        dict(runner_prices)
        if runner_prices is not None
        else {**STANDARD_MODEL_PRICES, **settings.model_token_prices}
    )
    resolved_judge_prices = (
        dict(judge_prices) if judge_prices is not None else resolved_runner_prices
    )
    runner_normal, runner_cached, runner_output_rate = price_tuple_decimal(
        model, resolved_runner_prices
    )
    runner_peak = max(runner_normal, runner_cached, runner_output_rate)
    judge_peak = (
        max(price_tuple_decimal(effective_judge_model, resolved_judge_prices))
        if live_judge
        else Decimal()
    )
    max_eval_usd = Decimal(str(settings.max_eval_usd))

    per_trial: dict[tuple[str, str], tuple[int, int, Decimal, int, int, Decimal]] = {}
    inputs = outputs = largest = 0
    cost_dec = Decimal()
    for variant_id, variant in variants.items():
        for task in suite.tasks:
            if provider == "mock":
                breakdown = mock_input_breakdown(task, variant)
                runner_in = (
                    (breakdown.system_prompt_tokens or 0)
                    + (breakdown.tool_schema_tokens or 0)
                    + (breakdown.history_tokens or 0)
                )
                runner_out = estimate_tokens(f"Mock response for {task.title}.")
            elif provider == "codex-oauth":
                runner_in = codex_first_request_input_tokens(task, variant)
                runner_out = min(1024, settings.max_tokens_per_task)
            else:
                runner_in = api_first_request_input_tokens(settings, task, variant)
                runner_out = min(1024, settings.max_tokens_per_task)
            runner_cost = estimate_cost_decimal(
                model, runner_in, 0, runner_out, prices=resolved_runner_prices
            )
            judge_in = judge_out = 0
            judge_cost = Decimal()
            if live_judge:
                judge_in = (
                    4096
                    + estimate_tokens(task.prompt)
                    + runner_out
                    + sum(estimate_tokens(c.description) for c in task.rubric)
                    + 256
                )
                judge_out = 256
                judge_cost = estimate_cost_decimal(
                    effective_judge_model, judge_in, 0, judge_out, prices=resolved_judge_prices
                )
            per_trial[(variant_id, task.task_id)] = (
                runner_in,
                runner_out,
                runner_cost,
                judge_in,
                judge_out,
                judge_cost,
            )
            inputs += runner_in + judge_in
            outputs += runner_out + judge_out
            cost_dec += runner_cost + judge_cost
            largest = max(largest, runner_in + runner_out + judge_in + judge_out)
    inputs *= runs_per_task
    outputs *= runs_per_task
    cost_dec *= runs_per_task
    cost = float(cost_dec)
    within_tokens = (
        inputs + outputs <= settings.max_run_tokens and largest <= settings.max_tokens_per_task
    )
    within_cost = cost_dec <= max_eval_usd
    warnings: list[str] = []

    projected_tokens = 0
    projected_usd = Decimal()
    token_warning_added = False
    cost_warning_added = False
    trial_num = 0
    for run_idx in range(1, runs_per_task + 1):
        for task in suite.tasks:
            for variant_id in variants:
                trial_num += 1
                (
                    runner_in,
                    runner_out,
                    runner_cost,
                    judge_in,
                    judge_out,
                    judge_cost,
                ) = per_trial[(variant_id, task.task_id)]
                runner_total = runner_in + runner_out
                label = f"trial #{trial_num} ({variant_id}, {task.task_id}, run {run_idx})"
                if provider == "codex-oauth":
                    req_tokens = max(runner_in + 1, settings.max_tokens_per_task)
                    req_usd = (Decimal(req_tokens) * runner_peak) / _MILLION
                    rem_tokens = settings.max_run_tokens - projected_tokens
                    rem_usd = max_eval_usd - projected_usd
                    if runner_in + 1 > settings.max_tokens_per_task or req_tokens > rem_tokens:
                        within_tokens = False
                        if not token_warning_added:
                            token_warning_added = True
                            warnings.append(
                                f"Codex launch for {label} requires reserving {req_tokens:,} "
                                f"tokens (first-request input {runner_in:,}, full per-task token "
                                f"cap {settings.max_tokens_per_task:,}), exceeding projected "
                                f"remaining run tokens ({rem_tokens:,})."
                            )
                    if req_usd > rem_usd:
                        within_cost = False
                        if not cost_warning_added:
                            cost_warning_added = True
                            warnings.append(
                                f"Codex launch for {model} on {label} requires reserving "
                                f"${float(req_usd):.6f} at peak unit rate, exceeding projected "
                                f"remaining cost budget (${float(rem_usd):.6f})."
                            )
                elif provider == "openai-api":
                    min_api_tokens = runner_in + 16
                    min_api_usd = (
                        Decimal(runner_in) * max(runner_normal, runner_cached)
                        + Decimal(16) * runner_output_rate
                    ) / _MILLION
                    rem_tokens = settings.max_run_tokens - projected_tokens
                    rem_usd = max_eval_usd - projected_usd
                    if min_api_tokens > settings.max_tokens_per_task or min_api_tokens > rem_tokens:
                        within_tokens = False
                        if not token_warning_added:
                            token_warning_added = True
                            warnings.append(
                                f"Responses API launch for {label} requires at least "
                                f"{min_api_tokens:,} tokens (first-request input {runner_in:,}), "
                                f"exceeding per-task cap ({settings.max_tokens_per_task:,}) or "
                                f"projected remaining run tokens ({rem_tokens:,})."
                            )
                    if min_api_usd > rem_usd:
                        within_cost = False
                        if not cost_warning_added:
                            cost_warning_added = True
                            warnings.append(
                                f"Responses API launch for {model} on {label} requires at least "
                                f"${float(min_api_usd):.6f}, exceeding projected remaining cost "
                                f"budget (${float(rem_usd):.6f})."
                            )
                projected_tokens += runner_total
                projected_usd += runner_cost
                if live_judge:
                    judge_headroom = settings.max_tokens_per_task - runner_total
                    req_judge_tokens = max(judge_in + 1, judge_headroom)
                    req_judge_usd = (Decimal(req_judge_tokens) * judge_peak) / _MILLION
                    rem_tokens = settings.max_run_tokens - projected_tokens
                    rem_usd = max_eval_usd - projected_usd
                    if judge_headroom < judge_in + 1 or req_judge_tokens > rem_tokens:
                        within_tokens = False
                        if not token_warning_added:
                            token_warning_added = True
                            warnings.append(
                                f"Live judge launch for {label} requires reserving "
                                f"{req_judge_tokens:,} tokens against projected remaining run "
                                f"tokens ({rem_tokens:,}) and per-task headroom "
                                f"({judge_headroom:,})."
                            )
                    if req_judge_usd > rem_usd:
                        within_cost = False
                        if not cost_warning_added:
                            cost_warning_added = True
                            warnings.append(
                                f"Live judge launch for {effective_judge_model} on {label} "
                                f"requires reserving ${float(req_judge_usd):.6f} at peak unit "
                                f"rate, exceeding projected remaining cost budget "
                                f"(${float(rem_usd):.6f})."
                            )
                    projected_tokens += judge_in + judge_out
                    projected_usd += judge_cost

    if provider != "mock":
        warnings.append(
            "Live usage is estimated. Additional context and turns change actual usage."
        )
    if inputs + outputs > settings.max_run_tokens:
        warnings.append("Estimated usage exceeds the run token budget.")
    if largest > settings.max_tokens_per_task:
        warnings.append("Estimated usage exceeds the per-task token budget.")
    if cost_dec > max_eval_usd:
        warnings.append("Estimated cost exceeds the run cost budget.")
    return DryRunPlan(
        suite_name=suite.suite_name,
        provider=provider,
        model=model,
        variant_ids=list(variants),
        task_ids=[task.task_id for task in suite.tasks],
        runs_per_task=runs_per_task,
        total_trials=len(variants) * len(suite.tasks) * runs_per_task,
        estimated_input_tokens=inputs,
        estimated_output_tokens=outputs,
        estimated_total_tokens=inputs + outputs,
        estimated_cost_usd=cost,
        within_token_budget=within_tokens,
        within_cost_budget=within_cost,
        warnings=warnings,
    )


def _percentile(values: list[int], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


class MetricTask(Protocol):
    """Task metadata required to aggregate persisted trial results."""

    @property
    def category(self) -> str: ...

    @property
    def expected_tools(self) -> Sequence[str] | None: ...


_UNSCORED_JUDGE_STATUSES = ("error", "timeout", "budget_aborted", "skipped")


def intent_score_for_trial(row: TaskResultRecord) -> float | None:
    """Resolve a trial's intent score, excluding failed runner or unscored/failed judge runs."""
    if row.status != "ok":
        return None
    trace = row.trace_json
    judge_status = trace.get("judge_status")
    raw_judge_error = trace.get("judge_error")
    has_judge_error = (isinstance(raw_judge_error, str) and bool(raw_judge_error.strip())) or (
        raw_judge_error is not None
        and not isinstance(raw_judge_error, str)
        and bool(raw_judge_error)
    )
    if judge_status in _UNSCORED_JUDGE_STATUSES or has_judge_error:
        return None
    if "intent_score_source" in trace:
        value = trace.get("intent_score_value")
        return float(value) if value is not None else None
    if "intent_score_value" in trace:
        value = trace.get("intent_score_value")
        return float(value) if value is not None else None
    return row.intent_fulfillment_score


def _component_tool_count(row: TaskResultRecord, count_field: str, rate_field: str) -> int | None:
    if count_field in row.trace_json:
        return int(row.trace_json[count_field])
    if rate_field in row.trace_json and row.tool_calls_total > 0:
        rate = row.trace_json[rate_field]
        if type(rate) in (int, float) and 0 <= rate <= 1:
            return round(float(rate) * row.tool_calls_total)
    if count_field == "tool_calls_argument_valid" and row.tool_calls_total > 0:
        facts = row.trace_json.get("tool_call_facts")
        valid_facts = (
            facts
            if isinstance(facts, list) and all(isinstance(item, dict) for item in facts)
            else []
        )
        min_valid = sum(1 for item in valid_facts if item.get("arguments_valid") is True)
        max_valid = row.tool_calls_total - sum(
            1 for item in valid_facts if item.get("arguments_valid") is False
        )
        lower = max(min_valid, row.tool_calls_correct)
        return lower if lower == max_valid else None
    if count_field == "tool_calls_selection_correct" and row.tool_calls_total > 0:
        return row.tool_calls_correct if row.tool_calls_correct == row.tool_calls_total else None
    return row.tool_calls_correct


def _aggregate(
    results: Sequence[TaskResultRecord],
    tasks: Mapping[str, MetricTask],
    model: str,
    prices: Mapping[str, tuple[float, float, float]],
) -> CategoryMetrics:
    count = len(results)
    passed = sum(row.passed_one_shot for row in results)
    inputs = sum(row.input_tokens for row in results)
    cached = sum(row.cached_input_tokens for row in results)
    outputs = sum(row.output_tokens for row in results)
    tokens = inputs + outputs
    total_tools = sum(row.tool_calls_total for row in results)
    expected_sets = [tasks[row.task_id].expected_tools for row in results]
    no_tools: float | None
    if not results or any(exp is not None and bool(exp) for exp in expected_sets):
        no_tools = 0.0
    elif any(exp is None for exp in expected_sets):
        no_tools = None
    else:
        no_tools = 1.0
    per_task: dict[str, list[bool]] = defaultdict(list)
    for row in results:
        per_task[row.task_id].append(row.passed_one_shot)
    latencies = [row.latency_ms for row in results]
    cost = estimate_cost_usd(model, inputs, cached, outputs, prices=prices)
    intent_scores = [value for row in results if (value := intent_score_for_trial(row)) is not None]
    selection_counts = [
        _component_tool_count(row, "tool_calls_selection_correct", "tool_selection_accuracy")
        for row in results
    ]
    arg_valid_counts = [
        _component_tool_count(row, "tool_calls_argument_valid", "argument_validity_rate")
        for row in results
    ]
    tool_selection_accuracy: float | None
    if not total_tools:
        tool_selection_accuracy = no_tools
    elif any(item is None for item in selection_counts):
        tool_selection_accuracy = None
    else:
        tool_selection_accuracy = (
            sum(item for item in selection_counts if item is not None) / total_tools
        )
    argument_validity_rate: float | None
    if not total_tools:
        argument_validity_rate = no_tools
    elif any(item is None for item in arg_valid_counts):
        argument_validity_rate = None
    else:
        argument_validity_rate = (
            sum(item for item in arg_valid_counts if item is not None) / total_tools
        )
    return CategoryMetrics(
        trials_total=count,
        trials_ok=sum(row.status == "ok" for row in results),
        tool_call_accuracy=sum(row.tool_calls_correct for row in results) / total_tools
        if total_tools
        else no_tools,
        tool_selection_accuracy=tool_selection_accuracy,
        argument_validity_rate=argument_validity_rate,
        error_rate=sum(
            bool(row.error_count or row.status != "ok" or not row.passed_one_shot)
            for row in results
        )
        / count
        if count
        else 0.0,
        intent_fulfillment_rate=fmean(intent_scores) if intent_scores else None,
        judge_scored_trials=len(intent_scores),
        judge_coverage_rate=len(intent_scores) / count if count else 0.0,
        one_shot_pass_rate=passed / count if count else 0.0,
        input_tokens=inputs,
        cached_input_tokens=cached,
        output_tokens=outputs,
        reasoning_output_tokens=sum(row.reasoning_output_tokens for row in results),
        total_tokens=tokens,
        estimated_cost_usd=cost,
        cost_per_success_usd=cost / passed if passed else None,
        latency_p50_ms=_percentile(latencies, 0.5),
        latency_p95_ms=_percentile(latencies, 0.95),
        avg_turns=fmean(row.turns for row in results) if count else 0.0,
        redundant_tool_call_rate=sum(row.tool_calls_redundant for row in results) / total_tools
        if total_tools
        else 0.0,
        pass_variance=fmean(pvariance(values) for values in per_task.values()) if per_task else 0.0,
        pass_at_k_consistency=fmean(all(values) for values in per_task.values())
        if per_task
        else 0.0,
        accuracy_per_1k_tokens=passed * 1000 / tokens if tokens else 0.0,
    )


def aggregate_variant_metrics(
    results: Sequence[TaskResultRecord],
    tasks_by_id: Mapping[str, MetricTask],
    model: str,
    baseline: VariantMetrics | None = None,
    *,
    baseline_results: Sequence[TaskResultRecord] | None = None,
    prices: Mapping[str, tuple[float, float, float]] = STANDARD_MODEL_PRICES,
) -> VariantMetrics:
    """Aggregate one variant and compare with a matched baseline trial set."""
    if not results:
        raise EvalMetricsError("Cannot aggregate a variant without trials.")
    first = results[0]
    if any(
        (row.variant_id, row.variant_sha256) != (first.variant_id, first.variant_sha256)
        for row in results
    ):
        raise EvalMetricsError("Results mix variants or prompt revisions.")
    metrics = _aggregate(results, tasks_by_id, model, prices)
    categories: dict[str, list[TaskResultRecord]] = defaultdict(list)
    for row in results:
        categories[tasks_by_id[row.task_id].category].append(row)
    deltas: dict[str, float | None] = {}
    if baseline is not None:
        for key, value in metrics.model_dump().items():
            before = getattr(baseline, key)
            deltas[key] = (
                float(value - before) if value is not None and before is not None else None
            )
        if baseline_results is not None:
            baseline_intent = {
                (row.task_id, row.trial_index): score
                for row in baseline_results
                if (score := intent_score_for_trial(row)) is not None
            }
            paired_intent_deltas = [
                score - baseline_intent[(row.task_id, row.trial_index)]
                for row in results
                if (score := intent_score_for_trial(row)) is not None
                and (row.task_id, row.trial_index) in baseline_intent
            ]
            deltas["intent_fulfillment_rate"] = (
                fmean(paired_intent_deltas) if paired_intent_deltas else None
            )
        else:
            deltas["intent_fulfillment_rate"] = None
    return VariantMetrics(
        **metrics.model_dump(),
        variant_id=first.variant_id,
        variant_sha256=first.variant_sha256,
        token_savings_pct=100
        * (baseline.total_tokens - metrics.total_tokens)
        / baseline.total_tokens
        if baseline and baseline.total_tokens
        else None,
        by_category={
            category: _aggregate(rows, tasks_by_id, model, prices)
            for category, rows in sorted(categories.items())
        },
        delta_vs_baseline=deltas,
    )


class EvalMetricsError(PromptValidationError):
    """Raised when results cannot be aggregated under one metric definition."""
