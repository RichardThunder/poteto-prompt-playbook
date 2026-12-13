"""Pydantic v2 domain models for persisted playbook entities."""

from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(tz=UTC).isoformat()


def hash_url(normalized_url: str) -> str:
    """Return deterministic SHA-256 hex digest for a normalized URL."""
    return sha256(normalized_url.encode("utf-8")).hexdigest()


class FetchCursor(BaseModel):
    """Tracks incremental scraping watermark per source and handle."""

    model_config = ConfigDict(extra="forbid")

    source: str
    handle: str
    newest_tweet_id: str | None = None
    oldest_tweet_id: str | None = None
    updated_at: str = Field(default_factory=utc_now_iso)


class ThreadDetailTarget(BaseModel):
    tweet_id: str = Field(pattern=r"^[0-9]+$")
    seed_ids: list[str]
    attempts: int = Field(default=0, ge=0)
    expand_thread: bool = False


class ThreadDetailQueue(BaseModel):
    targets: list[ThreadDetailTarget] = Field(default_factory=list)


class PostRecord(BaseModel):
    """A scraped public X post from the target handle."""

    model_config = ConfigDict(extra="forbid")

    tweet_id: str
    handle: str
    conversation_id: str | None = None
    quoted_tweet_id: str | None = None
    url: str
    text: str
    created_at: str | None = None
    is_pinned: bool = False
    is_reply: bool = False
    is_repost: bool = False
    raw_json: dict[str, Any] = Field(default_factory=dict)
    fetched_at: str = Field(default_factory=utc_now_iso)


class LinkRecord(BaseModel):
    """An external link referenced inside one or more posts."""

    model_config = ConfigDict(extra="forbid")

    url_hash: str
    original_url: str
    resolved_url: str | None = None
    domain: str | None = None
    link_type: Literal["github", "blog", "docs", "x_article", "other"] = "other"
    title: str | None = None
    content_markdown: str | None = None
    content_sha256: str | None = None
    fetch_status: Literal["pending", "ok", "error", "skipped"] = "pending"
    http_status: int | None = None
    error_message: str | None = None
    fetched_at: str | None = None


type TechniqueDimension = Literal[
    "prompt_text",
    "tool_calling",
    "cot_reasoning",
    "subagent_isolation",
    "context_cache",
    "layered_instructions",
    "output_control",
    "guardrails_feedback",
]


class TechniqueRecord(BaseModel):
    """An extracted prompt/agent optimization technique tied to source evidence."""

    model_config = ConfigDict(extra="forbid")

    technique_id: str
    dimension: TechniqueDimension
    title: str
    summary: str
    actionable_rule: str
    evidence_tweet_id: str | None = None
    evidence_url_hash: str | None = None
    evidence_quote: str
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    created_at: str = Field(default_factory=utc_now_iso)


type AnalysisSource = Literal["post", "link"]


class AnalyzeMode(StrEnum):
    HEURISTIC = "heuristic"
    CODEX_OAUTH = "codex-oauth"


class AnalysisStateRecord(BaseModel):
    """Last analysis attempt for one archived source."""

    model_config = ConfigDict(extra="forbid")

    source_type: AnalysisSource
    source_id: str
    content_sha256: str
    is_relevant: bool
    relevance_score: float = Field(ge=0, le=1)
    status: Literal["ok", "error"]
    error_message: str | None = None
    analyzer_mode: AnalyzeMode
    analyzed_at: str = Field(default_factory=utc_now_iso)


class EvalRunRecord(BaseModel):
    """Metadata for one benchmark evaluation run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    suite_name: str
    provider: str
    model: str
    metrics_schema_version: str = "1.0.0"
    runs_per_task: int = 1
    status: Literal["running", "completed", "aborted_budget", "failed"] = "running"
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: str | None = None
    config_json: dict[str, Any] = Field(default_factory=dict)


class TaskResultRecord(BaseModel):
    """Result and metrics for a single (run, variant, task, trial) execution."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    variant_id: str
    variant_sha256: str
    task_id: str
    trial_index: int = 0
    passed_one_shot: bool = False
    tool_calls_total: int = 0
    tool_calls_correct: int = 0
    tool_calls_redundant: int = 0
    error_count: int = 0
    intent_fulfillment_score: float = Field(default=0.0, ge=0.0, le=1.0)
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0
    latency_ms: int = 0
    turns: int = 0
    status: Literal["ok", "error", "timeout", "budget_aborted"] = "ok"
    error_message: str | None = None
    trace_json: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)
