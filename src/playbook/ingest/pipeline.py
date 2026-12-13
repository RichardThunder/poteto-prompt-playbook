"""Coordinate source ingestion, durable references, and cursor advancement."""

import asyncio
import re
from collections import defaultdict
from pathlib import Path

import structlog

from playbook.config import Settings
from playbook.exceptions import IngestError
from playbook.ingest.ego_browser import (
    BacklogCheckpoint,
    EgoBrowserSource,
    _read_state,
    _write_state,
)
from playbook.ingest.file_source import load_snapshot
from playbook.ingest.link_fetcher import LinkFetcher, RenderedReader, make_link
from playbook.ingest.models import (
    HANDLE_PATTERN,
    ExtractedLink,
    IngestSource,
    IngestSummary,
    select_posts,
    tweet_order,
)
from playbook.ingest.url_utils import extract_links, normalize_url, validate_fetch_url
from playbook.storage import FetchCursor, LinkRecord, PlaybookRepository, hash_url
from playbook.storage.models import ThreadDetailQueue

FEEDS = ("posts", "replies")


def _cache_links(links: list[LinkRecord]) -> dict[str, LinkRecord]:
    cached = {}
    for link in links:
        if link.fetch_status == "ok":
            cached[link.url_hash] = link
            try:
                cached[hash_url(normalize_url(link.original_url))] = link
            except ValueError:
                continue
    return cached


class IngestPipeline:
    def __init__(
        self,
        settings: Settings,
        repository: PlaybookRepository,
        *,
        rendered_reader: RenderedReader | None = None,
    ) -> None:
        self._repository = repository
        self._settings = settings
        self._rendered_reader = rendered_reader

    async def run(
        self,
        handle: str,
        source: IngestSource,
        *,
        incremental: bool = True,
        input_path: Path | None = None,
        max_posts: int = 100,
        max_scrolls: int = 30,
        skip_links: bool = False,
        refresh_links: bool = False,
    ) -> IngestSummary:
        handle = handle.removeprefix("@").lower()
        if re.fullmatch(HANDLE_PATTERN, handle) is None:
            raise IngestError("Use an X handle of 1-15 letters, digits, or underscores.")
        if min(max_posts, max_scrolls) < 1 or (skip_links and refresh_links):
            raise IngestError(
                "Use positive --max-posts and --max-scrolls, and choose at most one link flag."
            )
        if (source == IngestSource.FILE) != (input_path is not None):
            raise IngestError(
                "--input is required for --source file and applies only to that source."
            )

        repo = self._repository
        cursor = repo.get_cursor(source, handle)
        watermark = cursor.newest_tweet_id if incremental and cursor else None
        checkpoint = None
        browser = None
        browser_feeds: dict[str, FetchCursor | None] = {}
        feed_watermarks: dict[str, str | None] = {}
        thread_queue = ThreadDetailQueue()
        checkpoint_path = self._settings.raw_dir / f"{handle}.backlog.json"
        if input_path is not None:
            snapshot = load_snapshot(input_path, handle)
            if snapshot.has_feed_metadata:
                # Overlapping feeds and thread enrichment can supply unseen IDs
                # below the shared bound. Deduplicate them against the archive.
                existing = repo.get_existing_tweet_ids([post.tweet_id for post in snapshot.posts])
                rows = [
                    post
                    for post in snapshot.posts
                    if not incremental or post.tweet_id not in existing
                ]
                selected = select_posts(rows, None, max_posts)
            else:
                selected = select_posts(snapshot.posts, watermark, max_posts)
        else:
            browser = EgoBrowserSource(self._settings)
            browser_feeds = {name: repo.get_cursor(f"{source}:{name}", handle) for name in FEEDS}
            # Never inherit a legacy shared watermark onto a feed without its own verified cursor;
            # rescan and deduplicate against archived posts until each feed establishes its bound.
            feed_watermarks = {
                name: row.newest_tweet_id if row else None for name, row in browser_feeds.items()
            }
            extra_archived_ids = (
                repo.list_tweet_ids(handle)
                if incremental
                and watermark is not None
                and any(r is None for r in browser_feeds.values())
                else None
            )
            thread_queue = repo.get_thread_detail_queue(handle)
            if incremental:
                checkpoint = _read_state(checkpoint_path, BacklogCheckpoint)
                if checkpoint is not None and (
                    checkpoint.watermark != watermark
                    or checkpoint.feed_watermarks != feed_watermarks
                    or repo.get_existing_tweet_ids(list(checkpoint.archived_ids))
                    != checkpoint.archived_ids
                ):
                    checkpoint = None
            snapshot = await asyncio.to_thread(
                browser.fetch,
                handle,
                watermark,
                max_posts,
                incremental,
                max_scrolls=max_scrolls,
                checkpoint=checkpoint,
                thread_queue=thread_queue,
                feed_watermarks=feed_watermarks,
                extra_archived_ids=extra_archived_ids,
            )
            selected = snapshot.posts
        feed_snapshot = browser is not None or snapshot.has_feed_metadata
        posts = [raw.to_post(handle) for raw in selected]
        eligible_ids = [
            post.tweet_id for post in posts if not post.is_pinned and not post.is_repost
        ]
        cursor_deferred = snapshot.posts_invalid > 0 or (
            feed_snapshot
            and not (snapshot.feed_covered or snapshot.reached_watermark or snapshot.feed_exhausted)
        )
        summary = IngestSummary(
            source=source,
            handle=handle,
            posts_fetched=len(snapshot.posts) + snapshot.posts_invalid,
            posts_invalid=snapshot.posts_invalid,
            cursor_deferred=cursor_deferred,
        )

        jobs: dict[str, ExtractedLink] = {}
        references: dict[str, set[str]] = defaultdict(set)
        for post in posts:
            for link in extract_links(post):
                jobs.setdefault(link.url_hash, link)
                references[link.url_hash].add(post.tweet_id)

        browser_failed = False

        async def read_rendered_page(url: str) -> str:
            nonlocal browser_failed
            assert browser is not None
            try:
                return await asyncio.to_thread(browser.read_rendered_page, url)
            except IngestError:
                browser_failed = True
                raise

        if not skip_links:
            for stored in repo.list_links(handle):
                if stored.fetch_status != "ok" or refresh_links:
                    try:
                        fetch_url = validate_fetch_url(stored.resolved_url or stored.original_url)
                    except ValueError:
                        fetch_url = None
                    jobs.setdefault(
                        stored.url_hash,
                        ExtractedLink(
                            original_url=stored.original_url,
                            normalized_url=normalize_url(fetch_url) if fetch_url else None,
                            fetch_url=fetch_url,
                            url_hash=stored.url_hash,
                        ),
                    )
        cached = _cache_links(repo.list_links()) if jobs else {}
        if skip_links:
            outcomes = [
                (cached.get(link.url_hash) or make_link(link), True) for link in jobs.values()
            ]
        else:
            reader = self._rendered_reader or (read_rendered_page if browser is not None else None)
            fetcher = LinkFetcher(self._settings, reader)
            outcomes = await fetcher.fetch(list(jobs.values()), cached, refresh_links)

        pending_heads = dict(checkpoint.pending_feed_heads) if checkpoint else {}
        for name in FEEDS:
            if head := snapshot.feed_head_ids.get(name):
                pending_heads[name] = max(head, pending_heads.get(name, head), key=tweet_order)
        with repo.transaction() as write:
            if browser is not None and write.get_thread_detail_queue(handle) != thread_queue:
                raise IngestError(
                    "The thread detail queue changed during ingestion. Retry the run."
                )
            ids = [post.tweet_id for post in posts]
            existing = write.get_existing_tweet_ids(ids)
            summary.posts_new = len(set(ids) - existing)
            write.upsert_posts(posts)
            if browser is None and feed_snapshot and not summary.cursor_deferred:
                # Without per-row feed membership, a truncated import cannot
                # certify coverage until the omitted originals are archived.
                required = set(pending_heads.values()) | {
                    post.tweet_id
                    for post in snapshot.posts
                    if not post.is_pinned and not post.is_repost
                }
                summary.cursor_deferred = write.get_existing_tweet_ids(list(required)) != required
            if snapshot.resolved_thread_seeds:
                write.update_post_conversations(handle, snapshot.resolved_thread_seeds)
            if browser is not None:
                updated_queue = ThreadDetailQueue(targets=snapshot.pending_thread_targets)
                if updated_queue != thread_queue:
                    write.save_thread_detail_queue(handle, updated_queue)
            # Pick one result per canonical URL, preferring successful content to errors.
            canonical: dict[str, tuple[LinkRecord, bool]] = {}
            for link, skipped in outcomes:
                previous = canonical.get(link.url_hash)
                if previous is None or (
                    previous[0].fetch_status != "ok" and link.fetch_status == "ok"
                ):
                    canonical[link.url_hash] = (link, skipped)
            current = {link.url_hash: link for link in write.list_links()} if outcomes else {}
            for link, skipped in canonical.values():
                if link.url_hash not in current or (
                    not skipped and (refresh_links or current[link.url_hash].fetch_status != "ok")
                ):
                    write.upsert_link(link)
                if skipped:
                    summary.links_skipped += 1
                elif link.fetch_status == "ok":
                    summary.links_ok += 1
                else:
                    summary.links_failed += 1
            for original, (link, _) in zip(jobs, outcomes, strict=True):
                if original != link.url_hash:
                    write.merge_unresolved_link(original, link.url_hash)
                for tweet_id in references[original]:
                    write.link_post_to_url(tweet_id, link.url_hash)

            current_cursor = write.get_cursor(source, handle)
            newest = current_cursor.newest_tweet_id if current_cursor else None
            oldest = min(eligible_ids, key=tweet_order, default=None)
            if current_cursor:
                oldest = min(
                    filter(None, (oldest, current_cursor.oldest_tweet_id)),
                    key=tweet_order,
                    default=None,
                )
            if not summary.cursor_deferred:
                if feed_snapshot:
                    heads = []
                    for name in FEEDS:
                        feed_source = f"{source}:{name}"
                        current_feed = write.get_cursor(feed_source, handle)
                        if browser is not None and (
                            current_cursor != cursor or current_feed != browser_feeds[name]
                        ):
                            raise IngestError(
                                "The feed cursor changed during ingestion. Retry the run."
                            )
                        head = max(
                            filter(
                                None,
                                (
                                    pending_heads.get(name),
                                    current_feed.newest_tweet_id if current_feed else None,
                                ),
                            ),
                            key=tweet_order,
                            default=None,
                        )
                        if head:
                            heads.append(head)
                        write.upsert_cursor(
                            FetchCursor(source=feed_source, handle=handle, newest_tweet_id=head)
                        )
                    newest = min(heads, key=tweet_order, default=newest)
                else:
                    newest = max(
                        filter(None, [newest, *eligible_ids]), key=tweet_order, default=None
                    )
            summary.newest_tweet_id = newest
            summary.oldest_tweet_id = oldest
            if newest or oldest:
                write.upsert_cursor(
                    FetchCursor(
                        source=source,
                        handle=handle,
                        newest_tweet_id=summary.newest_tweet_id,
                        oldest_tweet_id=summary.oldest_tweet_id,
                    )
                )

        if browser is not None:
            if incremental:
                if cursor_deferred and not snapshot.posts_invalid:
                    depths = dict(checkpoint.scroll_depths) if checkpoint else {}
                    for name, depth in snapshot.scroll_depths.items():
                        depths[name] = max(depth, depths.get(name, 0))
                    _write_state(
                        checkpoint_path,
                        BacklogCheckpoint(
                            watermark=watermark,
                            pending_feed_heads=pending_heads,
                            archived_ids=set(eligible_ids)
                            | (checkpoint.archived_ids if checkpoint else set()),
                            scroll_depths=depths,
                            feed_watermarks=feed_watermarks,
                        ),
                    )
                elif not cursor_deferred:
                    checkpoint_path.unlink(missing_ok=True)
            if not browser_failed:
                await asyncio.to_thread(browser.finish)

        structlog.get_logger().info("ingest_completed", **summary.model_dump())
        return summary
