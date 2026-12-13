"""Versioned prompt contracts."""

import re
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from playbook.analyze.taxonomy import DIMENSIONS
from playbook.prompts._files import relative_path
from playbook.storage.models import TechniqueDimension

type NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
type ReasoningEffort = Literal["low", "medium", "high"]

_TAXONOMY_CODES = frozenset(spec.code for spec in DIMENSIONS)
_STATUS_URL = re.compile(r"(?:x|twitter)\.com/[^\s]*\bstatus(?:es)?/", re.IGNORECASE)


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_kind: Literal["taxonomy_principle", "ingested_tweet", "ingested_link"]
    ref_id: str
    note: NonBlank

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if self.source_kind == "taxonomy_principle":
            if self.ref_id not in _TAXONOMY_CODES or _STATUS_URL.search(self.note):
                raise ValueError("taxonomy evidence must cite D1 through D8 without a status URL")
        elif self.source_kind == "ingested_tweet":
            if re.fullmatch(r"[0-9]+", self.ref_id) is None:
                raise ValueError("tweet evidence requires a numeric tweet_id")
        elif re.fullmatch(r"[0-9a-fA-F]{64}", self.ref_id) is None:
            raise ValueError("link evidence requires a SHA-256 url_hash")
        return self


class PromptVariantManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Annotated[str, Field(pattern=r"^(baseline|opt)_[a-z0-9_]+_v[0-9]+$")]
    version: Annotated[int, Field(gt=0)]
    category: Literal["baseline", "ablation", "composite"]
    description: NonBlank
    target_dimensions: list[TechniqueDimension]
    applied_techniques: list[NonBlank]
    evidence_refs: list[EvidenceRef]
    reasoning_effort: ReasoningEffort | None = None
    template_file: str
    static_prefix_file: str | None = None
    tool_descriptions_override: dict[NonBlank, NonBlank] = Field(default_factory=dict)
    layered_skills: dict[NonBlank, NonBlank] = Field(default_factory=dict)

    @field_validator("template_file", "static_prefix_file")
    @classmethod
    def validate_file(cls, value: str | None) -> str | None:
        if value is not None and not relative_path(value).endswith(".md"):
            raise ValueError("prompt files must be Markdown (.md)")
        return value

    @model_validator(mode="after")
    def validate_version_and_dimensions(self) -> Self:
        if not self.id.endswith(f"_v{self.version}"):
            raise ValueError("version must match the ID suffix")
        dimensions = set(self.target_dimensions)
        if len(dimensions) != len(self.target_dimensions):
            raise ValueError("target_dimensions must be unique")
        if self.category != "baseline" and not dimensions:
            raise ValueError("optimized variants require target_dimensions")
        if (
            self.category == "ablation"
            and len(dimensions) != 1
            and dimensions != {"context_cache", "layered_instructions"}
        ):
            raise ValueError("ablation requires one dimension or the D5+D6 pair")
        return self


class LoadedPromptVariant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    manifest: PromptVariantManifest
    manifest_path: Path
    template: str = Field(repr=False)
    system_prompt: str
    static_prefix: str
    content_sha256: str
    char_count: int
    estimated_tokens: int


class PromptDiff(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    base_id: str
    target_id: str
    char_delta: int
    token_delta: int
    token_delta_pct: float
    added_dimensions: list[TechniqueDimension]
    added_techniques: list[str]
    reasoning_effort_change: tuple[ReasoningEffort | None, ReasoningEffort | None] | None
    tool_description_changes: dict[str, tuple[str | None, str | None]]
    layered_skill_changes: dict[str, tuple[str | None, str | None]]
    unified_diff: str
