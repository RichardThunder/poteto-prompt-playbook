"""Offline unit tests for storage migrations, idempotency, and repository operations."""

from pathlib import Path

from playbook.storage import (
    Database,
    EvalRunRecord,
    FetchCursor,
    LinkRecord,
    PlaybookRepository,
    PostRecord,
    TaskResultRecord,
    TechniqueRecord,
    hash_url,
)


def test_migrations_are_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path / "playbook.db")
    first = db.migrate()
    second = db.migrate()

    assert first == [1, 2, 3]
    assert second == []


def test_cursor_and_post_upsert_are_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path / "playbook.db")
    db.migrate()
    repo = PlaybookRepository(db)

    repo.upsert_cursor(
        FetchCursor(
            source="ego-browser",
            handle="poteto",
            newest_tweet_id="200",
            oldest_tweet_id="100",
        )
    )
    # Updating only newest_tweet_id must preserve oldest_tweet_id
    repo.upsert_cursor(
        FetchCursor(
            source="ego-browser",
            handle="poteto",
            newest_tweet_id="250",
            oldest_tweet_id=None,
        )
    )
    cursor = repo.get_cursor("ego-browser", "poteto")
    assert cursor is not None
    assert cursor.newest_tweet_id == "250"
    assert cursor.oldest_tweet_id == "100"

    post = PostRecord(
        tweet_id="250",
        handle="poteto",
        url="https://x.com/poteto/status/250",
        text="Initial text",
        created_at="2026-10-01T00:00:00Z",
    )
    repo.upsert_posts([post])
    repo.upsert_posts([post.model_copy(update={"text": "Updated text"})])

    posts = repo.list_posts(handle="poteto")
    assert len(posts) == 1
    assert posts[0].text == "Updated text"


def test_post_links_techniques_and_eval_results(tmp_path: Path) -> None:
    db = Database(tmp_path / "playbook.db")
    db.migrate()
    repo = PlaybookRepository(db)

    repo.upsert_posts(
        [
            PostRecord(
                tweet_id="300",
                handle="poteto",
                url="https://x.com/poteto/status/300",
                text="Prompt optimization writeup https://example.com/post",
                created_at="2026-10-02T00:00:00Z",
            )
        ]
    )

    url = "https://example.com/post"
    url_digest = hash_url(url)
    repo.upsert_link(
        LinkRecord(
            url_hash=url_digest,
            original_url="https://t.co/abc",
            resolved_url=url,
            domain="example.com",
            link_type="blog",
            title="Prompting Notes",
            fetch_status="ok",
            http_status=200,
        ),
        tweet_id="300",
    )
    linked = repo.list_links_for_post("300")
    assert len(linked) == 1
    assert linked[0].resolved_url == url

    repo.upsert_technique(
        TechniqueRecord(
            technique_id="tech_001",
            dimension="tool_calling",
            title="Trim verbose tool schemas",
            summary="Remove repetitive prose in parameter descriptions.",
            actionable_rule="Keep each tool parameter description under 12 words.",
            evidence_tweet_id="300",
            evidence_url_hash=url_digest,
            evidence_quote="Short schemas cut input tokens without hurting accuracy.",
        )
    )

    repo.upsert_eval_run(
        EvalRunRecord(
            run_id="run_001",
            suite_name="default",
            provider="codex-oauth",
            model="gpt-5.4",
            status="completed",
            total_tokens=1200,
        )
    )
    repo.upsert_task_result(
        TaskResultRecord(
            run_id="run_001",
            variant_id="baseline_standard_v1",
            variant_sha256="deadbeef",
            task_id="task_001",
            trial_index=0,
            passed_one_shot=True,
            tool_calls_total=3,
            tool_calls_correct=3,
            intent_fulfillment_score=1.0,
            input_tokens=1000,
            cached_input_tokens=600,
            output_tokens=200,
            reasoning_output_tokens=40,
            latency_ms=1450,
            turns=2,
        )
    )

    counts = repo.counts()
    assert counts == {
        "posts": 1,
        "links": 1,
        "techniques": 1,
        "eval_runs": 1,
        "task_results": 1,
    }
