"""Versioned evaluation contracts."""

from collections.abc import Mapping
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from playbook.prompts.datasets import ObservedToolCall
from playbook.storage.models import EvalRunRecord

METRICS_SCHEMA_VERSION = "2.2.0"
type EvalProvider = Literal["codex-oauth", "openai-api", "mock"]
type TrialStatus = Literal["ok", "error", "timeout", "budget_aborted"]
type Count = Annotated[int, Field(ge=0)]
type Fraction = Annotated[float, Field(ge=0, le=1)]


class EvalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class TrialUsage(EvalModel):
    input_tokens: Count = 0
    cached_input_tokens: Count = 0
    cache_write_input_tokens: Count = 0
    output_tokens: Count = 0
    reasoning_output_tokens: Count = 0

    @model_validator(mode="after")
    def validate_subsets(self) -> Self:
        if self.cached_input_tokens + self.cache_write_input_tokens > self.input_tokens:
            raise ValueError("cached and cache-write input exceeds total input")
        if self.reasoning_output_tokens > self.output_tokens:
            raise ValueError("reasoning output exceeds total output")
        return self

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, other: "TrialUsage") -> "TrialUsage":
        return TrialUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            cache_write_input_tokens=self.cache_write_input_tokens + other.cache_write_input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_output_tokens=self.reasoning_output_tokens + other.reasoning_output_tokens,
        )


class ToolCallFact(EvalModel):
    tool: str
    is_error: bool
    arguments_valid: bool
    signature_sha256: str
    started_seq: Annotated[int, Field(ge=1)] | None = None
    completed_seq: Annotated[int, Field(ge=1)] | None = None
    matched_assertions: list[int] = Field(default_factory=list)
    matched_sequence_steps: list[tuple[int, int]] = Field(default_factory=list)
    matched_sequence_steps_any_error: list[tuple[int, int]] = Field(default_factory=list)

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

    @field_validator("matched_sequence_steps", "matched_sequence_steps_any_error", mode="before")
    @classmethod
    def _coerce_sequence_pairs(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [
                tuple(item) if isinstance(item, list) and len(item) == 2 else item for item in value
            ]
        return value

    @model_validator(mode="after")
    def validate_causal_interval(self) -> Self:
        if (
            self.started_seq is not None
            and self.completed_seq is not None
            and self.completed_seq < self.started_seq
        ):
            raise ValueError("completed_seq cannot precede started_seq")
        return self


class InputTokenBreakdown(EvalModel):
    source: Literal["measured", "estimated"]
    system_prompt_tokens: Count | None = None
    tool_schema_tokens: Count | None = None
    history_tokens: Count | None = None


class TrialExecution(EvalModel):
    final_output: str = ""
    tool_calls: list[ObservedToolCall] = Field(default_factory=list)
    tool_call_facts: list[ToolCallFact] = Field(default_factory=list)
    usage: TrialUsage = Field(default_factory=TrialUsage)
    input_token_breakdown: InputTokenBreakdown | None = None
    latency_ms: Count = 0
    turns: Count = 0
    status: TrialStatus = "ok"
    error_message: str | None = None
    loaded_skills: list[dict[str, Any]] = Field(default_factory=list)
    tool_trace_truncated: bool = False
    raw_events_truncated: bool = False
    raw_events: list[dict[str, Any]] = Field(default_factory=list)


class AssertionOutcome(EvalModel):
    kind: str
    passed: bool
    detail: str


class DeterministicScore(EvalModel):
    passed_all: bool
    assertion_outcomes: list[AssertionOutcome]
    tool_calls_total: Count
    tool_calls_correct: Count
    tool_calls_selection_correct: Count
    tool_calls_argument_valid: Count
    tool_calls_redundant: Count
    error_count: Count
    deterministic_intent_score: Fraction


class JudgeCriterionScore(EvalModel):
    name: str
    score: Fraction
    rationale: str


class JudgeResult(EvalModel):
    weighted_score: Fraction
    criteria: list[JudgeCriterionScore]
    judge_model: str
    usage: TrialUsage = Field(default_factory=TrialUsage)


class DryRunPlan(EvalModel):
    suite_name: str
    provider: EvalProvider
    model: str
    variant_ids: list[str]
    task_ids: list[str]
    runs_per_task: int
    total_trials: Count
    estimated_input_tokens: Count
    estimated_output_tokens: Count
    estimated_total_tokens: Count
    estimated_cost_usd: float
    within_token_budget: bool
    within_cost_budget: bool
    warnings: list[str]


class CategoryMetrics(EvalModel):
    trials_total: Count
    trials_ok: Count
    tool_call_accuracy: Fraction | None
    tool_selection_accuracy: Fraction | None
    argument_validity_rate: Fraction | None
    error_rate: Fraction
    intent_fulfillment_rate: Fraction | None
    judge_scored_trials: Count
    judge_coverage_rate: Fraction
    one_shot_pass_rate: Fraction
    input_tokens: Count
    cached_input_tokens: Count
    output_tokens: Count
    reasoning_output_tokens: Count
    total_tokens: Count
    estimated_cost_usd: float
    cost_per_success_usd: float | None
    latency_p50_ms: float
    latency_p95_ms: float
    avg_turns: float
    redundant_tool_call_rate: Fraction
    pass_variance: Fraction
    pass_at_k_consistency: Fraction
    accuracy_per_1k_tokens: float


class VariantMetrics(CategoryMetrics):
    variant_id: str
    variant_sha256: str
    token_savings_pct: float | None
    by_category: dict[str, CategoryMetrics]
    delta_vs_baseline: dict[str, float | None]


class EvalRunSummary(EvalModel):
    run: EvalRunRecord
    variants: list[VariantMetrics]
