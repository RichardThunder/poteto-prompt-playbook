"""SQLite connection management and sequential schema migrations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from playbook.exceptions import StorageError

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial_schema",
        """
        CREATE TABLE IF NOT EXISTS fetch_cursors (
            source TEXT NOT NULL,
            handle TEXT NOT NULL,
            newest_tweet_id TEXT,
            oldest_tweet_id TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (source, handle)
        );

        CREATE TABLE IF NOT EXISTS posts (
            tweet_id TEXT PRIMARY KEY,
            handle TEXT NOT NULL,
            conversation_id TEXT,
            quoted_tweet_id TEXT,
            url TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT,
            is_pinned INTEGER NOT NULL DEFAULT 0,
            is_reply INTEGER NOT NULL DEFAULT 0,
            is_repost INTEGER NOT NULL DEFAULT 0,
            raw_json TEXT NOT NULL DEFAULT '{}',
            fetched_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_posts_handle_created
            ON posts(handle, created_at DESC);

        CREATE TABLE IF NOT EXISTS links (
            url_hash TEXT PRIMARY KEY,
            original_url TEXT NOT NULL,
            resolved_url TEXT,
            domain TEXT,
            link_type TEXT NOT NULL DEFAULT 'other',
            title TEXT,
            content_markdown TEXT,
            content_sha256 TEXT,
            fetch_status TEXT NOT NULL DEFAULT 'pending',
            http_status INTEGER,
            error_message TEXT,
            fetched_at TEXT
        );

        CREATE TABLE IF NOT EXISTS post_links (
            tweet_id TEXT NOT NULL,
            url_hash TEXT NOT NULL,
            PRIMARY KEY (tweet_id, url_hash),
            FOREIGN KEY (tweet_id) REFERENCES posts(tweet_id) ON DELETE CASCADE,
            FOREIGN KEY (url_hash) REFERENCES links(url_hash) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS techniques (
            technique_id TEXT PRIMARY KEY,
            dimension TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            actionable_rule TEXT NOT NULL,
            evidence_tweet_id TEXT,
            evidence_url_hash TEXT,
            evidence_quote TEXT NOT NULL,
            confidence REAL NOT NULL DEFAULT 0.8,
            created_at TEXT NOT NULL,
            FOREIGN KEY (evidence_tweet_id) REFERENCES posts(tweet_id) ON DELETE SET NULL,
            FOREIGN KEY (evidence_url_hash) REFERENCES links(url_hash) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS eval_runs (
            run_id TEXT PRIMARY KEY,
            suite_name TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            metrics_schema_version TEXT NOT NULL,
            runs_per_task INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            config_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS task_results (
            run_id TEXT NOT NULL,
            variant_id TEXT NOT NULL,
            variant_sha256 TEXT NOT NULL,
            task_id TEXT NOT NULL,
            trial_index INTEGER NOT NULL DEFAULT 0,
            passed_one_shot INTEGER NOT NULL DEFAULT 0,
            tool_calls_total INTEGER NOT NULL DEFAULT 0,
            tool_calls_correct INTEGER NOT NULL DEFAULT 0,
            tool_calls_redundant INTEGER NOT NULL DEFAULT 0,
            error_count INTEGER NOT NULL DEFAULT 0,
            intent_fulfillment_score REAL NOT NULL DEFAULT 0.0,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            cached_input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            reasoning_output_tokens INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0,
            turns INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            error_message TEXT,
            trace_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            PRIMARY KEY (run_id, variant_id, task_id, trial_index),
            FOREIGN KEY (run_id) REFERENCES eval_runs(run_id) ON DELETE CASCADE
        );
        """,
    ),
    (
        2,
        "thread_detail_queue",
        """
        CREATE TABLE IF NOT EXISTS thread_detail_queues (
            handle TEXT PRIMARY KEY,
            queue_json TEXT NOT NULL
        );
        """,
    ),
    (
        3,
        "analysis_state",
        """
        CREATE TABLE IF NOT EXISTS analysis_state (
            source_type TEXT NOT NULL CHECK (source_type IN ('post', 'link')),
            source_id TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            is_relevant INTEGER NOT NULL CHECK (is_relevant IN (0, 1)),
            relevance_score REAL NOT NULL CHECK (relevance_score BETWEEN 0 AND 1),
            status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
            error_message TEXT,
            analyzer_mode TEXT NOT NULL CHECK (analyzer_mode IN ('heuristic', 'codex-oauth')),
            analyzed_at TEXT NOT NULL,
            PRIMARY KEY (source_type, source_id)
        );
        CREATE INDEX IF NOT EXISTS idx_techniques_evidence_tweet
            ON techniques(evidence_tweet_id);
        CREATE INDEX IF NOT EXISTS idx_techniques_evidence_link
            ON techniques(evidence_url_hash);
        """,
    ),
]


class Database:
    """SQLite database wrapper with WAL mode and idempotent migrations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection inside a transaction."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise StorageError(f"SQLite operation failed on {self.db_path}: {exc}") from exc
        finally:
            conn.close()

    @contextmanager
    def connect_readonly(self, *, immutable: bool = False) -> Iterator[sqlite3.Connection]:
        """Read from an existing database in a single read-only transaction."""
        try:
            resolved = self.db_path.resolve()
            if immutable:
                wal_path = Path(f"{resolved}-wal")
                if wal_path.exists() and wal_path.stat().st_size > 0:
                    raise StorageError(
                        f"Cannot open {self.db_path} as immutable while a non-empty WAL exists."
                    )
            mode = "mode=ro&immutable=1" if immutable else "mode=ro"
            conn = sqlite3.connect(f"{resolved.as_uri()}?{mode}", uri=True, isolation_level=None)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA query_only = ON")
                conn.execute("BEGIN DEFERRED")
                try:
                    yield conn
                finally:
                    conn.execute("ROLLBACK")
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not read SQLite snapshot at {self.db_path}.") from exc

    def migrate(self) -> list[int]:
        """Apply any pending schema migrations in order and return applied versions."""
        applied_now: list[int] = []
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
            existing = {int(row["version"]) for row in rows}

            for version, name, ddl in MIGRATIONS:
                if version in existing:
                    continue
                conn.executescript(ddl)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
                    (version, name),
                )
                applied_now.append(version)
        return applied_now
