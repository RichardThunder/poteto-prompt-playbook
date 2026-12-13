"""Typed analysis inputs, validated extraction drafts, and run summaries."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from playbook.storage.models import (
    AnalysisSource,
    LinkRecord,
    PostRecord,
    TechniqueDimension,
)
from playbook.storage.models import (
    AnalysisStateRecord as AnalysisStateRecord,
)
from playbook.storage.models import (
    AnalyzeMode as AnalyzeMode,
)

type NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class AnalysisUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: AnalysisSource
    posts: tuple[PostRecord, ...] = ()
    links: tuple[LinkRecord, ...] = ()

    def sources(self) -> tuple[tuple[str | None, str | None, str], ...]:
        """Return source IDs together with the actual text used to verify quotes."""
        return (
            *((post.tweet_id, None, post.text) for post in self.posts),
            *((None, link.url_hash, link.content_markdown or "") for link in self.links),
        )


class RelevanceResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_relevant: bool
    score: float = Field(ge=0, le=1)
    matched_dimensions: tuple[TechniqueDimension, ...] = ()
    matched_signals: tuple[str, ...] = ()


class ExtractedTechniqueDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: TechniqueDimension
    title: NonBlank
    summary: NonBlank
    actionable_rule: NonBlank
    evidence_tweet_id: str | None = None
    evidence_url_hash: str | None = None
    evidence_quote: NonBlank
    confidence: float = Field(ge=0, le=1)


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_output_tokens: int = Field(default=0, ge=0)

    @property
    def total(self) -> int:
        """Cached and reasoning tokens are details of input and output respectively."""
        return self.input_tokens + self.output_tokens

    def add(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_output_tokens=self.reasoning_output_tokens + other.reasoning_output_tokens,
        )


class AnalyzeSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    units_scanned: int = 0
    relevant: int = 0
    skipped: int = 0
    techniques_by_dimension: dict[TechniqueDimension, int] = Field(default_factory=dict)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    errors: int = 0
