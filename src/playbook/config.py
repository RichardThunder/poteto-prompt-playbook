"""Centralized configuration loaded from environment variables and `.env`."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

type TokenRate = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Settings(BaseSettings):
    """Application settings with strict `PLAYBOOK_` environment variable binding."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="PLAYBOOK_",
        extra="ignore",
    )

    # Storage and workspace directories
    db_path: Path = Field(default=Path("data/playbook.db"))
    raw_dir: Path = Field(default=Path("data/raw"))
    reports_dir: Path = Field(default=Path("reports"))
    prompts_dir: Path = Field(default=Path("prompts"))
    datasets_dir: Path = Field(default=Path("datasets"))

    # X.com ingestion via ego-browser and external link fetching
    ego_browser_bin: str = Field(default="ego-browser")
    ingest_handle: str = Field(default="poteto")
    http_timeout_seconds: float = Field(default=20.0, gt=0)
    link_concurrency: int = Field(default=4, ge=1, le=16)

    # LLM evaluation via official Codex CLI (ChatGPT OAuth) or optional API key
    llm_provider: Literal["codex-oauth", "openai-api", "mock"] = Field(default="codex-oauth")
    codex_bin: str = Field(default="codex")
    openai_model: str = Field(default="gpt-5.4")
    judge_model: str = Field(default="gpt-5.4")
    openai_responses_url: str | None = None
    model_token_prices: dict[str, tuple[TokenRate, TokenRate, TokenRate]] = Field(
        default_factory=dict
    )

    # Budget, rate-limit, and sandbox guardrails
    m6_unlimited_budget: bool = False
    max_run_tokens: int = Field(default=500_000, ge=1)
    max_tokens_per_task: int = Field(default=40_000, ge=1)
    max_eval_usd: float = Field(default=10.0, ge=0.0)
    max_turns: int = Field(default=12, ge=1)
    max_concurrency: int = Field(default=2, ge=1, le=8)
    task_timeout_seconds: float = Field(default=180.0, gt=0)

    # Logging
    log_level: str = Field(default="INFO")


def get_settings() -> Settings:
    """Load fresh settings instance from the current environment."""
    return Settings()
