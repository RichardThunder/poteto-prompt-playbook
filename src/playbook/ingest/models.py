"""Validated input and result contracts for ingestion."""

from enum import StrEnum
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from playbook.storage import PostRecord
from playbook.storage.models import ThreadDetailTarget


class IngestSource(StrEnum):
    EGO_BROWSER = "ego-browser"
    FILE = "file"


HANDLE_PATTERN = r"^[A-Za-z0-9_]{1,15}$"


def tweet_order(tweet_id: str) -> tuple[int, int | str]:
    """Use integer ordering for snowflakes and a stable fallback for snapshot IDs."""
    if tweet_id.isascii() and tweet_id.isdecimal() and len(tweet_id) <= 32:
        return (1, int(tweet_id))
    return (0, tweet_id)


class RawTweet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tweet_id: str = Field(min_length=1, max_length=256)
    url: str = Field(min_length=1)
    text: str
    created_at: str | None = None
    conversation_id: str | None = None
    quoted_tweet_id: str | None = None
    is_pinned: bool = False
    is_reply: bool = False
    is_repost: bool = False
    links: list[str] = Field(default_factory=list)
    raw_json: dict[str, Any] = Field(default_factory=dict)

    def to_post(self, handle: str) -> PostRecord:
        data = self.model_dump(exclude={"links"})
        if self.links:
            data["raw_json"]["snapshot_links"] = self.links
        return PostRecord(handle=handle, **data)


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handle: str | None = Field(default=None, pattern=HANDLE_PATTERN)
    posts: list[RawTweet]
    # Browser sources report coverage across all requested feeds.
    reached_watermark: bool = False
    feed_exhausted: bool = False
    feed_covered: bool = False
    stalled: bool = False
    scroll_depths: dict[str, int] = Field(default_factory=dict)
    feed_head_ids: dict[str, str] = Field(
        default_factory=dict, validation_alias=AliasChoices("feed_head_ids", "feed_heads")
    )
    feed_only: bool = False
    pending_thread_targets: list[ThreadDetailTarget] = Field(default_factory=list)
    resolved_thread_seeds: dict[str, str] = Field(default_factory=dict)
    posts_invalid: int = Field(default=0, ge=0, exclude=True)

    @property
    def has_feed_metadata(self) -> bool:
        return bool(
            self.model_fields_set
            & {"feed_head_ids", "feed_only", "feed_covered", "reached_watermark", "feed_exhausted"}
        )


class ExtractedLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original_url: str
    normalized_url: str | None
    fetch_url: str | None = None
    url_hash: str


class IngestSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: IngestSource
    handle: str
    posts_fetched: int = 0
    posts_new: int = 0
    posts_invalid: int = 0
    links_ok: int = 0
    links_failed: int = 0
    links_skipped: int = 0
    newest_tweet_id: str | None = None
    oldest_tweet_id: str | None = None
    cursor_deferred: bool = False


def select_posts(posts: list[RawTweet], watermark: str | None, max_posts: int) -> list[RawTweet]:
    """Keep pinned posts and reposts outside the original-post quota."""
    eligible: dict[str, RawTweet] = {}
    for post in posts:
        if (
            post.is_pinned
            or post.is_repost
            or watermark is None
            or tweet_order(post.tweet_id) > tweet_order(watermark)
        ):
            eligible.setdefault(post.tweet_id, post)
    ordered = sorted(eligible.values(), key=lambda post: tweet_order(post.tweet_id))
    return [post for post in ordered if not post.is_pinned and not post.is_repost][:max_posts] + [
        post for post in ordered if post.is_pinned or post.is_repost
    ]
