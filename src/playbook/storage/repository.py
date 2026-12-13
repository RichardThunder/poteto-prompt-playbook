"""Repository methods for idempotent SQLite persistence."""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from playbook.exceptions import ReportError, StorageError
from playbook.storage.db import Database
from playbook.storage.models import (
    AnalysisSource,
    AnalysisStateRecord,
    EvalRunRecord,
    FetchCursor,
    LinkRecord,
    PostRecord,
    TaskResultRecord,
    TechniqueRecord,
    ThreadDetailQueue,
)


def _row_to_cursor(row: sqlite3.Row) -> FetchCursor:
    return FetchCursor(
        source=str(row["source"]),
        handle=str(row["handle"]),
        newest_tweet_id=row["newest_tweet_id"],
        oldest_tweet_id=row["oldest_tweet_id"],
        updated_at=str(row["updated_at"]),
    )


def _row_to_post(row: sqlite3.Row) -> PostRecord:
    return PostRecord(
        tweet_id=str(row["tweet_id"]),
        handle=str(row["handle"]),
        conversation_id=row["conversation_id"],
        quoted_tweet_id=row["quoted_tweet_id"],
        url=str(row["url"]),
        text=str(row["text"]),
        created_at=row["created_at"],
        is_pinned=bool(row["is_pinned"]),
        is_reply=bool(row["is_reply"]),
        is_repost=bool(row["is_repost"]),
        raw_json=json.loads(str(row["raw_json"])),
        fetched_at=str(row["fetched_at"]),
    )


def _row_to_link(row: sqlite3.Row) -> LinkRecord:
    return LinkRecord(
        url_hash=str(row["url_hash"]),
        original_url=str(row["original_url"]),
        resolved_url=row["resolved_url"],
        domain=row["domain"],
        link_type=row["link_type"],
        title=row["title"],
        content_markdown=row["content_markdown"],
        content_sha256=row["content_sha256"],
        fetch_status=row["fetch_status"],
        http_status=row["http_status"],
        error_message=row["error_message"],
        fetched_at=row["fetched_at"],
    )


def _sanitize_error_identifier(value: object) -> str:
    if not isinstance(value, str) or not value:
        return "[redacted]"
    from playbook.report.analysis import ExcerptSanitizer

    return ExcerptSanitizer().text(value, 120) or "[redacted]"


def _row_to_eval_run(row: sqlite3.Row) -> EvalRunRecord:
    fields = dict(row)
    try:
        fields["config_json"] = json.loads(fields["config_json"])
        return EvalRunRecord.model_validate(fields)
    except (ValueError, TypeError, RecursionError):
        safe_run = _sanitize_error_identifier(row["run_id"])
        raise ReportError(f"Invalid evaluation record for run {safe_run!r}.") from None


class PlaybookRepository:
    """High-level storage repository with idempotent UPSERT semantics."""

    def __init__(self, db: Database, connection: sqlite3.Connection | None = None) -> None:
        self.db = db
        self._connection = connection

    @contextmanager
    def transaction(self) -> Iterator["PlaybookRepository"]:
        """Bind ingest writes and cursor reads to a single serialized transaction."""
        with self.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield PlaybookRepository(self.db, connection)

    @contextmanager
    def read_snapshot(self, *, immutable: bool = False) -> Iterator["PlaybookRepository"]:
        """Bind related reads to a single read-only transaction."""
        with self.db.connect_readonly(immutable=immutable) as connection:
            yield PlaybookRepository(self.db, connection)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._connection is not None:
            yield self._connection
        else:
            with self.db.connect() as connection:
                yield connection

    def get_archived_tweet_url(self, tweet_id: str) -> str | None:
        """Read the archived URL if the database supports post storage."""
        row = self._read_archive_row("posts", "SELECT url FROM posts WHERE tweet_id = ?", tweet_id)
        return row["url"] if row is not None else None

    def get_archived_link_source(self, url_hash: str) -> tuple[str | None, str | None]:
        """Read the archived destination and title if link storage exists."""
        row = self._read_archive_row(
            "links",
            "SELECT resolved_url, original_url, title FROM links WHERE url_hash = ?",
            url_hash.lower(),
        )
        if row is None:
            return None, None
        return row["resolved_url"] or row["original_url"], row["title"]

    def _read_archive_row(self, table: str, query: str, source_id: str) -> sqlite3.Row | None:
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
            ).fetchone()
            return conn.execute(query, (source_id,)).fetchone() if exists else None

    def get_cursor(self, source: str, handle: str) -> FetchCursor | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM fetch_cursors WHERE source = ? AND handle = ?",
                (source, handle),
            ).fetchone()
            return _row_to_cursor(row) if row is not None else None

    def upsert_cursor(self, cursor: FetchCursor) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO fetch_cursors (
                    source, handle, newest_tweet_id, oldest_tweet_id, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source, handle) DO UPDATE SET
                    newest_tweet_id = COALESCE(
                        excluded.newest_tweet_id, fetch_cursors.newest_tweet_id
                    ),
                    oldest_tweet_id = COALESCE(
                        excluded.oldest_tweet_id, fetch_cursors.oldest_tweet_id
                    ),
                    updated_at = excluded.updated_at
                WHERE (excluded.newest_tweet_id IS NOT NULL
                       AND excluded.newest_tweet_id IS NOT fetch_cursors.newest_tweet_id)
                   OR (excluded.oldest_tweet_id IS NOT NULL
                       AND excluded.oldest_tweet_id IS NOT fetch_cursors.oldest_tweet_id)
                """,
                (
                    cursor.source,
                    cursor.handle,
                    cursor.newest_tweet_id,
                    cursor.oldest_tweet_id,
                    cursor.updated_at,
                ),
            )

    def get_thread_detail_queue(self, handle: str) -> ThreadDetailQueue:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT queue_json FROM thread_detail_queues WHERE handle = ?", (handle,)
            ).fetchone()
        if row is None:
            return ThreadDetailQueue()
        return ThreadDetailQueue.model_validate_json(row["queue_json"])

    def save_thread_detail_queue(self, handle: str, queue: ThreadDetailQueue) -> None:
        with self._connect() as conn:
            if queue.targets:
                conn.execute(
                    """
                    INSERT INTO thread_detail_queues (handle, queue_json) VALUES (?, ?)
                    ON CONFLICT(handle) DO UPDATE SET queue_json = excluded.queue_json
                    """,
                    (handle, queue.model_dump_json()),
                )
            else:
                conn.execute("DELETE FROM thread_detail_queues WHERE handle = ?", (handle,))

    def update_post_conversations(self, handle: str, conversations: dict[str, str]) -> None:
        if conversations:
            with self._connect() as conn:
                conn.executemany(
                    "UPDATE posts SET conversation_id = ? WHERE handle = ? AND tweet_id = ?",
                    [(root, handle, tweet_id) for tweet_id, root in conversations.items()],
                )

    def upsert_posts(self, posts: list[PostRecord]) -> int:
        if not posts:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO posts (
                    tweet_id, handle, conversation_id, quoted_tweet_id, url, text,
                    created_at, is_pinned, is_reply, is_repost, raw_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tweet_id) DO UPDATE SET
                    conversation_id = COALESCE(excluded.conversation_id, posts.conversation_id),
                    quoted_tweet_id = COALESCE(excluded.quoted_tweet_id, posts.quoted_tweet_id),
                    text = excluded.text,
                    created_at = COALESCE(excluded.created_at, posts.created_at),
                    is_pinned = excluded.is_pinned,
                    is_reply = MAX(excluded.is_reply, posts.is_reply),
                    is_repost = MAX(excluded.is_repost, posts.is_repost),
                    raw_json = excluded.raw_json,
                    fetched_at = excluded.fetched_at
                WHERE (excluded.conversation_id IS NOT NULL
                       AND excluded.conversation_id IS NOT posts.conversation_id)
                   OR (excluded.quoted_tweet_id IS NOT NULL
                       AND excluded.quoted_tweet_id IS NOT posts.quoted_tweet_id)
                   OR (excluded.created_at IS NOT NULL
                       AND excluded.created_at IS NOT posts.created_at)
                   OR excluded.text IS NOT posts.text
                   OR excluded.is_pinned IS NOT posts.is_pinned
                   OR excluded.is_reply > posts.is_reply
                   OR excluded.is_repost > posts.is_repost
                   OR excluded.raw_json IS NOT posts.raw_json
                """,
                [
                    (
                        p.tweet_id,
                        p.handle,
                        p.conversation_id,
                        p.quoted_tweet_id,
                        p.url,
                        p.text,
                        p.created_at,
                        int(p.is_pinned),
                        int(p.is_reply),
                        int(p.is_repost),
                        json.dumps(p.raw_json, ensure_ascii=False),
                        p.fetched_at,
                    )
                    for p in posts
                ],
            )
        return len(posts)

    def list_posts(self, handle: str | None = None, limit: int = 100) -> list[PostRecord]:
        with self._connect() as conn:
            if handle is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM posts
                    WHERE handle = ?
                    ORDER BY created_at DESC, tweet_id DESC
                    LIMIT ?
                    """,
                    (handle, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM posts
                    ORDER BY created_at DESC, tweet_id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [_row_to_post(row) for row in rows]

    def upsert_link(self, link: LinkRecord, tweet_id: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO links (
                    url_hash, original_url, resolved_url, domain, link_type, title,
                    content_markdown, content_sha256, fetch_status, http_status,
                    error_message, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url_hash) DO UPDATE SET
                    resolved_url = COALESCE(excluded.resolved_url, links.resolved_url),
                    domain = COALESCE(excluded.domain, links.domain),
                    link_type = excluded.link_type,
                    title = COALESCE(excluded.title, links.title),
                    content_markdown = COALESCE(excluded.content_markdown, links.content_markdown),
                    content_sha256 = COALESCE(excluded.content_sha256, links.content_sha256),
                    fetch_status = excluded.fetch_status,
                    http_status = CASE WHEN excluded.fetch_status = 'error'
                                       THEN excluded.http_status
                                       ELSE COALESCE(excluded.http_status, links.http_status) END,
                    error_message = excluded.error_message,
                    fetched_at = COALESCE(excluded.fetched_at, links.fetched_at)
                """,
                (
                    link.url_hash,
                    link.original_url,
                    link.resolved_url,
                    link.domain,
                    link.link_type,
                    link.title,
                    link.content_markdown,
                    link.content_sha256,
                    link.fetch_status,
                    link.http_status,
                    link.error_message,
                    link.fetched_at,
                ),
            )
            if tweet_id is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO post_links (tweet_id, url_hash)
                    VALUES (?, ?)
                    """,
                    (tweet_id, link.url_hash),
                )

    def get_existing_tweet_ids(self, tweet_ids: list[str]) -> set[str]:
        existing: set[str] = set()
        with self._connect() as conn:
            for start in range(0, len(tweet_ids), 500):
                batch = tweet_ids[start : start + 500]
                placeholders = ", ".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT tweet_id FROM posts WHERE tweet_id IN ({placeholders})", batch
                )
                existing.update(str(row["tweet_id"]) for row in rows)
        return existing

    def list_tweet_ids(self, handle: str) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT tweet_id FROM posts WHERE handle = ?", (handle,))
            return {str(row["tweet_id"]) for row in rows}

    def list_links(self, handle: str | None = None) -> list[LinkRecord]:
        with self._connect() as conn:
            if handle is None:
                rows = conn.execute("SELECT * FROM links ORDER BY url_hash")
            else:
                rows = conn.execute(
                    """
                    SELECT DISTINCT l.* FROM links l
                    JOIN post_links pl ON pl.url_hash = l.url_hash
                    JOIN posts p ON p.tweet_id = pl.tweet_id
                    WHERE p.handle = ? ORDER BY l.url_hash
                    """,
                    (handle,),
                )
            return [_row_to_link(row) for row in rows]

    def link_post_to_url(self, tweet_id: str, url_hash: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO post_links (tweet_id, url_hash) VALUES (?, ?)",
                (tweet_id, url_hash),
            )

    def merge_unresolved_link(self, alias: str, canonical: str) -> None:
        """Move references from a provisional URL while preserving evidence."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM links WHERE url_hash = ? AND fetch_status != 'ok'", (alias,)
            ).fetchone()
            if row is None:
                return
            conn.execute(
                """
                INSERT OR IGNORE INTO post_links (tweet_id, url_hash)
                SELECT tweet_id, ? FROM post_links WHERE url_hash = ?
                """,
                (canonical, alias),
            )
            conn.execute(
                """
                DELETE FROM links WHERE url_hash = ? AND NOT EXISTS (
                    SELECT 1 FROM techniques WHERE evidence_url_hash = ?
                )
                """,
                (alias, alias),
            )

    def list_links_for_post(self, tweet_id: str) -> list[LinkRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT l.* FROM links l
                INNER JOIN post_links pl ON pl.url_hash = l.url_hash
                WHERE pl.tweet_id = ?
                """,
                (tweet_id,),
            ).fetchall()
            return [_row_to_link(row) for row in rows]

    def list_posts_for_analysis(self, handle: str | None = None) -> list[PostRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM posts
                WHERE is_repost = 0 AND (? IS NULL OR handle = ? COLLATE NOCASE)
                ORDER BY handle COLLATE NOCASE, created_at, length(tweet_id), tweet_id
                """,
                (handle, handle),
            )
            return [_row_to_post(row) for row in rows]

    def list_links_for_analysis(
        self, handle: str | None = None
    ) -> list[tuple[LinkRecord, tuple[str, ...]]]:
        with self._connect() as conn:
            links = conn.execute(
                """
                SELECT l.* FROM links l
                WHERE l.fetch_status = 'ok' AND trim(l.content_markdown) <> ''
                  AND (
                    EXISTS (
                      SELECT 1 FROM post_links pl JOIN posts p USING (tweet_id)
                      WHERE pl.url_hash = l.url_hash AND p.is_repost = 0
                        AND (? IS NULL OR p.handle = ? COLLATE NOCASE)
                    )
                    OR (? IS NULL AND NOT EXISTS (
                      SELECT 1 FROM post_links pl WHERE pl.url_hash = l.url_hash
                    ))
                  )
                ORDER BY l.url_hash
                """,
                (handle, handle, handle),
            )
            eligible = {
                row["url_hash"]: (_row_to_link(row), [])
                for row in links
                if str(row["content_markdown"]).strip()
            }
            for row in conn.execute(
                """
                SELECT pl.* FROM post_links pl JOIN posts p USING (tweet_id)
                WHERE p.is_repost = 0 AND (? IS NULL OR p.handle = ? COLLATE NOCASE)
                ORDER BY pl.tweet_id
                """,
                (handle, handle),
            ):
                if row["url_hash"] in eligible:
                    eligible[row["url_hash"]][1].append(str(row["tweet_id"]))
            return [(link, tuple(ids)) for link, ids in eligible.values()]

    def list_techniques(
        self, dimension: str | None = None, handle: str | None = None
    ) -> list[TechniqueRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.* FROM techniques t
                WHERE (? IS NULL OR t.dimension = ?)
                  AND (
                    EXISTS (
                      SELECT 1 FROM posts p
                      WHERE p.is_repost = 0 AND (? IS NULL OR p.handle = ? COLLATE NOCASE)
                        AND (p.tweet_id = t.evidence_tweet_id OR EXISTS (
                          SELECT 1 FROM post_links pl WHERE pl.tweet_id = p.tweet_id
                            AND pl.url_hash = t.evidence_url_hash
                        ))
                    )
                    OR (? IS NULL AND t.evidence_url_hash IS NOT NULL AND NOT EXISTS (
                      SELECT 1 FROM post_links pl WHERE pl.url_hash = t.evidence_url_hash
                    ))
                  )
                ORDER BY t.dimension, t.title, t.technique_id
                """,
                (dimension, dimension, handle, handle, handle),
            )
            return [TechniqueRecord.model_validate(dict(row)) for row in rows]

    def get_analysis_state(
        self, source_type: AnalysisSource, source_id: str
    ) -> AnalysisStateRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM analysis_state WHERE source_type = ? AND source_id = ?",
                (source_type, source_id),
            ).fetchone()
            return AnalysisStateRecord.model_validate(dict(row)) if row is not None else None

    def upsert_analysis_state(self, state: AnalysisStateRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO analysis_state (
                    source_type, source_id, content_sha256, is_relevant, relevance_score,
                    status, error_message, analyzer_mode, analyzed_at
                ) VALUES (
                    :source_type, :source_id, :content_sha256, :is_relevant,
                    :relevance_score, :status, :error_message, :analyzer_mode, :analyzed_at
                )
                ON CONFLICT(source_type, source_id) DO UPDATE SET
                    content_sha256 = excluded.content_sha256,
                    is_relevant = excluded.is_relevant,
                    relevance_score = excluded.relevance_score,
                    status = excluded.status,
                    error_message = excluded.error_message,
                    analyzer_mode = excluded.analyzer_mode,
                    analyzed_at = excluded.analyzed_at
                """,
                state.model_dump(),
            )

    def replace_techniques_for_source(
        self,
        source_type: AnalysisSource,
        source_id: str,
        techniques: Sequence[TechniqueRecord],
        state: AnalysisStateRecord,
    ) -> None:
        """Commit one source's techniques and successful state as a single update."""
        if (state.source_type, state.source_id, state.status) != (source_type, source_id, "ok"):
            raise StorageError("Technique replacement requires matching successful analysis state.")
        if self._connection is None:
            with self.transaction() as repo:
                repo.replace_techniques_for_source(source_type, source_id, techniques, state)
            return

        def belongs(technique: TechniqueRecord) -> bool:
            if source_type == "link":
                return technique.evidence_url_hash == source_id
            return technique.evidence_url_hash is None and technique.evidence_tweet_id == source_id

        if any(not belongs(technique) for technique in techniques):
            raise StorageError("Technique evidence does not belong to the replacement source.")
        ownership = (
            "evidence_url_hash IS ?"
            if source_type == "link"
            else "evidence_tweet_id IS ? AND evidence_url_hash IS NULL"
        )
        for technique in techniques:
            conflict = self._connection.execute(
                f"SELECT 1 FROM techniques WHERE technique_id = ? AND NOT ({ownership})",
                (technique.technique_id, source_id),
            ).fetchone()
            if conflict is not None:
                raise StorageError("Technique ID already belongs to another source.")
        self._connection.execute(f"DELETE FROM techniques WHERE {ownership}", (source_id,))
        for technique in techniques:
            self.upsert_technique(technique)
        self.upsert_analysis_state(state)

    def upsert_technique(self, technique: TechniqueRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO techniques (
                    technique_id, dimension, title, summary, actionable_rule,
                    evidence_tweet_id, evidence_url_hash, evidence_quote,
                    confidence, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(technique_id) DO UPDATE SET
                    dimension = excluded.dimension,
                    title = excluded.title,
                    summary = excluded.summary,
                    actionable_rule = excluded.actionable_rule,
                    evidence_tweet_id = excluded.evidence_tweet_id,
                    evidence_url_hash = excluded.evidence_url_hash,
                    evidence_quote = excluded.evidence_quote,
                    confidence = excluded.confidence
                """,
                (
                    technique.technique_id,
                    technique.dimension,
                    technique.title,
                    technique.summary,
                    technique.actionable_rule,
                    technique.evidence_tweet_id,
                    technique.evidence_url_hash,
                    technique.evidence_quote,
                    technique.confidence,
                    technique.created_at,
                ),
            )

    def get_eval_run(self, run_id: str) -> EvalRunRecord | None:
        """Look up a run by its persisted ID."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM eval_runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return _row_to_eval_run(row)

    def get_latest_eval_run(self) -> EvalRunRecord | None:
        """Return the most recently started run, including partial runs."""
        return next(iter(self.list_eval_runs(limit=1)), None)

    def list_eval_runs(self, limit: int = 20) -> list[EvalRunRecord]:
        """List recent runs in descending start order."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row_to_eval_run(row) for row in rows]

    def list_task_results(
        self, run_id: str, variant_id: str | None = None
    ) -> list[TaskResultRecord]:
        """Read all available trial results in stable variant, task and trial order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM task_results
                WHERE run_id = ? AND (? IS NULL OR variant_id = ?)
                ORDER BY variant_id, task_id, trial_index
                """,
                (run_id, variant_id, variant_id),
            ).fetchall()
        records = []
        for row in rows:
            fields = dict(row)
            try:
                fields["trace_json"] = json.loads(fields["trace_json"])
                records.append(TaskResultRecord.model_validate(fields))
            except (ValueError, TypeError, RecursionError):
                safe_run = _sanitize_error_identifier(run_id)
                safe_variant = _sanitize_error_identifier(row["variant_id"])
                safe_task = _sanitize_error_identifier(row["task_id"])
                raw_trial = row["trial_index"]
                trial_part = (
                    f", trial {raw_trial!r}" if type(raw_trial) is int and raw_trial >= 0 else ""
                )
                raise ReportError(
                    f"Invalid task result for run {safe_run!r}, variant {safe_variant!r}, "
                    f"task {safe_task!r}{trial_part}."
                ) from None
        return records

    def upsert_eval_run(self, run: EvalRunRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_runs (
                    run_id, suite_name, provider, model, metrics_schema_version,
                    runs_per_task, status, total_tokens, estimated_cost_usd,
                    started_at, finished_at, config_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    total_tokens = excluded.total_tokens,
                    estimated_cost_usd = excluded.estimated_cost_usd,
                    finished_at = excluded.finished_at,
                    config_json = excluded.config_json
                """,
                (
                    run.run_id,
                    run.suite_name,
                    run.provider,
                    run.model,
                    run.metrics_schema_version,
                    run.runs_per_task,
                    run.status,
                    run.total_tokens,
                    run.estimated_cost_usd,
                    run.started_at,
                    run.finished_at,
                    json.dumps(run.config_json, ensure_ascii=False),
                ),
            )

    def upsert_task_result(self, result: TaskResultRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO task_results (
                    run_id, variant_id, variant_sha256, task_id, trial_index,
                    passed_one_shot, tool_calls_total, tool_calls_correct,
                    tool_calls_redundant, error_count, intent_fulfillment_score,
                    input_tokens, cached_input_tokens, output_tokens,
                    reasoning_output_tokens, latency_ms, turns, status,
                    error_message, trace_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, variant_id, task_id, trial_index) DO UPDATE SET
                    passed_one_shot = excluded.passed_one_shot,
                    tool_calls_total = excluded.tool_calls_total,
                    tool_calls_correct = excluded.tool_calls_correct,
                    tool_calls_redundant = excluded.tool_calls_redundant,
                    error_count = excluded.error_count,
                    intent_fulfillment_score = excluded.intent_fulfillment_score,
                    input_tokens = excluded.input_tokens,
                    cached_input_tokens = excluded.cached_input_tokens,
                    output_tokens = excluded.output_tokens,
                    reasoning_output_tokens = excluded.reasoning_output_tokens,
                    latency_ms = excluded.latency_ms,
                    turns = excluded.turns,
                    status = excluded.status,
                    error_message = excluded.error_message,
                    trace_json = excluded.trace_json
                """,
                (
                    result.run_id,
                    result.variant_id,
                    result.variant_sha256,
                    result.task_id,
                    result.trial_index,
                    int(result.passed_one_shot),
                    result.tool_calls_total,
                    result.tool_calls_correct,
                    result.tool_calls_redundant,
                    result.error_count,
                    result.intent_fulfillment_score,
                    result.input_tokens,
                    result.cached_input_tokens,
                    result.output_tokens,
                    result.reasoning_output_tokens,
                    result.latency_ms,
                    result.turns,
                    result.status,
                    result.error_message,
                    json.dumps(result.trace_json, ensure_ascii=False),
                    result.created_at,
                ),
            )

    def counts(self) -> dict[str, int]:
        """Return row counts across core tables for diagnostics."""
        tables = ("posts", "links", "techniques", "eval_runs", "task_results")
        with self._connect() as conn:
            result: dict[str, int] = {}
            for table in tables:
                row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                result[table] = int(row["cnt"]) if row is not None else 0
            return result
