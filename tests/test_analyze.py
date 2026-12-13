"""Offline verification of the analysis pipeline and Codex JSONL adapter."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast, get_args

import pytest
from typer.testing import CliRunner

from playbook.analyze import AnalyzeMode, AnalyzePipeline
from playbook.analyze.classifier import RuleRelevanceFilter
from playbook.analyze.evidence import ground_technique
from playbook.analyze.extractor import CodexOAuthExtractor, HeuristicExtractor
from playbook.analyze.models import AnalysisUnit, ExtractedTechniqueDraft
from playbook.analyze.taxonomy import DIMENSIONS, get_dimension, get_dimension_by_code
from playbook.cli import app
from playbook.config import Settings
from playbook.exceptions import (
    AnalysisError,
    BudgetExceededError,
    RateLimitError,
    SandboxViolationError,
    StorageError,
)
from playbook.storage import Database, LinkRecord, PlaybookRepository, PostRecord
from playbook.storage.db import MIGRATIONS
from playbook.storage.models import TechniqueDimension

TECHNICAL = "Use few-shot examples to show valid prompt responses."


@pytest.fixture
def repo(tmp_path: Path) -> PlaybookRepository:
    db = Database(tmp_path / "analysis.db")
    db.migrate()
    return PlaybookRepository(db)


def post(tweet_id: str, text: str, **kwargs: Any) -> PostRecord:
    return PostRecord.model_validate(
        {
            "tweet_id": tweet_id,
            "url": f"https://x.com/poteto/status/{tweet_id}",
            "text": text,
            "handle": "poteto",
            **kwargs,
        }
    )


def link(text: str, **kwargs: Any) -> LinkRecord:
    return LinkRecord.model_validate(
        {
            "url_hash": "article",
            "original_url": "https://example.com/agent",
            "content_markdown": text,
            "content_sha256": "digest-1",
            "fetch_status": "ok",
            **kwargs,
        }
    )


def draft(**kwargs: Any) -> ExtractedTechniqueDraft:
    return ExtractedTechniqueDraft.model_validate(
        {
            "dimension": "prompt_text",
            "title": "Prefer concise examples",
            "summary": "Demonstrate valid responses with examples.",
            "actionable_rule": "Use few-shot examples for valid responses.",
            "evidence_tweet_id": "1",
            "evidence_quote": TECHNICAL,
            "confidence": 0.9,
            **kwargs,
        }
    )


def test_taxonomy_integrity() -> None:
    assert [spec.code for spec in DIMENSIONS] == [f"D{i}" for i in range(1, 9)]
    assert tuple(spec.dimension for spec in DIMENSIONS) == get_args(TechniqueDimension.__value__)
    for spec in DIMENSIONS:
        assert get_dimension_by_code(spec.code) is get_dimension(spec.dimension) is spec


@pytest.mark.parametrize(
    ("text", "relevant"),
    [
        (TECHNICAL, True),
        ("Set your API endpoint for a normal application.", False),
        ("Run unit tests before merging your CSS changes.", False),
        ("lol https://example.com/prompt-cache/", False),
        ("LLMs!", False),
        ("固定提示词缓存前缀并把动态状态后置。", True),
    ],
)
def test_relevance(text: str, relevant: bool) -> None:
    result = RuleRelevanceFilter().classify(
        AnalysisUnit(source_type="post", posts=(post("1", text),))
    )
    assert result.is_relevant is relevant
    if relevant:
        assert result.matched_dimensions and result.matched_signals


def test_all_dimensions_and_thread_context(repo: PlaybookRepository) -> None:
    posts = [
        post("1", TECHNICAL, conversation_id="1"),
        post("2", "Trim tool schemas. Limit the reasoning budget.", conversation_id="1"),
        post("3", "For coding agents, isolate subagents in separate worktrees."),
        post("4", "Coding agent delivery rules", conversation_id="4"),
        post("5", "Run unit tests before returning the result.", conversation_id="4"),
        post(
            "6", "Run unit tests before returning the result.", handle="other", conversation_id="4"
        ),
    ]
    article = link(
        "# Prompt techniques\n\n"
        "- Keep prompt cache prefixes fixed.\n"
        "- Load skills on demand.\n"
        "- Return JSON with the required fields."
    )
    repo.upsert_posts(posts)
    repo.upsert_link(article, tweet_id="1")
    repo.link_post_to_url("2", article.url_hash)
    assert repo.list_links_for_analysis("poteto") == [(article, ("1", "2"))]

    summary = AnalyzePipeline(Settings(), repo).run()
    records = repo.list_techniques()
    assert summary.units_scanned == 5
    assert set(summary.techniques_by_dimension) == {spec.dimension for spec in DIMENSIONS}
    assert len(records) == 8
    for record in records:
        if record.evidence_url_hash is not None:
            assert record.evidence_url_hash == article.url_hash
            assert article.content_markdown and record.evidence_quote in article.content_markdown
            assert record.evidence_tweet_id is None
        else:
            source = next(p for p in posts if p.tweet_id == record.evidence_tweet_id)
            assert record.evidence_quote in source.text
    assert [r.evidence_tweet_id for r in repo.list_techniques("guardrails_feedback")] == ["5"]
    assert len(repo.list_techniques(handle="POTETO")) == 8
    assert repo.list_techniques(handle="other") == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"evidence_quote": "Invented text"},
        {"evidence_tweet_id": "unrelated"},
        {"evidence_url_hash": "unrelated"},
        {"evidence_tweet_id": None},
    ],
)
def test_evidence_rejects_invalid_references_or_quotes(overrides: dict[str, Any]) -> None:
    unit = AnalysisUnit(source_type="post", posts=(post("1", TECHNICAL),))
    with pytest.raises(AnalysisError):
        ground_technique(draft(**overrides), unit)


def test_evidence_keeps_verbatim_whitespace_and_normalizes_identity() -> None:
    original = TECHNICAL.replace("examples to", "examples\n  to")
    unit = AnalysisUnit(source_type="post", posts=(post("1", original),))
    grounded = ground_technique(draft(), unit)
    assert grounded.evidence_quote == original
    assert ground_technique(draft(title="  PREFER  CONCISE EXAMPLES "), unit).technique_id == (
        grounded.technique_id
    )


def test_incremental_replaces_changed_sources_and_tracks_thread_membership(
    repo: PlaybookRepository,
) -> None:
    first = post("1", TECHNICAL, conversation_id="1")
    other = post("3", "Trim tool schemas in your agent.")
    article = link("Keep fixed prompt cache prefixes.")
    repo.upsert_posts([first, other])
    repo.upsert_link(article, tweet_id="1")
    pipeline = AnalyzePipeline(Settings(), repo)
    assert pipeline.run().relevant == 3
    assert pipeline.run().skipped == 3

    original = repo.get_analysis_state("post", "1")
    repo.upsert_posts([post("2", "This is thread context.", conversation_id="1")])
    assert pipeline.run().skipped == 2
    latest = repo.get_analysis_state("post", "1")
    assert original and latest and latest.content_sha256 != original.content_sha256
    sibling = repo.get_analysis_state("post", "2")
    assert sibling and sibling.content_sha256 == latest.content_sha256

    repo.upsert_posts([first.model_copy(update={"text": "Thanks!"})])
    repo.upsert_link(article.model_copy(update={"content_sha256": "digest-2"}), tweet_id="1")
    assert pipeline.run().skipped == 1
    assert {r.dimension for r in repo.list_techniques()} == {"context_cache", "tool_calling"}
    repo.upsert_link(link("Load skills on demand.", content_sha256="digest-3"), tweet_id="1")
    assert pipeline.run().skipped == 2
    assert {r.dimension for r in repo.list_techniques()} == {"layered_instructions", "tool_calling"}
    assert pipeline.run(since_last=False).skipped == 0
    assert len(repo.list_techniques()) == 2


def codex_output(message: str, *, tokens: int = 30) -> str:
    return "\n".join(
        [
            "Starting Codex",
            json.dumps(["unexpected non-event JSON"]),
            json.dumps(
                {"type": "item.completed", "item": {"type": "agent_message", "text": message}}
            ),
            json.dumps(
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": tokens,
                        "cached_input_tokens": 10,
                        "output_tokens": 20,
                        "reasoning_output_tokens": 7,
                    },
                }
            ),
        ]
    )


@pytest.fixture
def codex_child(monkeypatch: pytest.MonkeyPatch):
    popen = subprocess.Popen
    children: list[subprocess.Popen[bytes]] = []

    def install(*scripts: str, inspect=None):
        scripts_iter = iter(scripts)

        def launch(args: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
            if inspect:
                inspect(args, kwargs)
            script = next(scripts_iter)
            child = cast(
                "subprocess.Popen[bytes]", popen([sys.executable, "-u", "-c", script], **kwargs)
            )
            children.append(child)
            return child

        monkeypatch.setattr(subprocess, "Popen", launch)
        return children

    return install


def codex_script(output: str, tail: str = "") -> str:
    return f"import sys, time; prompt = sys.stdin.read(); print({output!r}); {tail}"


def test_codex_flags_sandbox_parsing_and_tokens(codex_child) -> None:
    sandboxes: list[Path] = []
    settings = Settings(task_timeout_seconds=17, openai_model="fixture-model")

    def inspect(args: list[str], kwargs: dict[str, Any]) -> None:
        sandbox = Path(args[args.index("-C") + 1])
        assert sandbox.is_dir() and not list(sandbox.iterdir())
        assert sandbox == kwargs["cwd"]
        sandboxes.append(sandbox)
        assert args[:2] == [settings.codex_bin, "exec"]
        assert {
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
        } <= set(args)
        assert args[args.index("-s") + 1] == "read-only"
        assert args[args.index("-m") + 1] == "fixture-model"
        assert kwargs.get("shell", False) is False
        assert {args[i + 1] for i, arg in enumerate(args) if arg == "--disable"} == {
            "shell_tool",
            "unified_exec",
            "apps",
        }
        assert {args[i + 1] for i, arg in enumerate(args) if arg == "-c"} == {
            'approval_policy="never"',
            'web_search="disabled"',
            "mcp_servers={}",
            'model_reasoning_effort="low"',
        }

    payload = json.dumps([draft().model_dump()])
    output = codex_output(f"```json\n{payload}\n```")
    script = codex_script(output, f"assert {TECHNICAL!r} in prompt")
    codex_child(script, script, inspect=inspect)
    adapter = CodexOAuthExtractor(settings)
    unit = AnalysisUnit(source_type="post", posts=(post("1", TECHNICAL),))
    assert adapter.extract(unit)[0].evidence_quote == TECHNICAL
    assert adapter.usage.total == 50
    assert adapter.usage.cached_input_tokens == 10 and adapter.usage.reasoning_output_tokens == 7
    adapter.extract(unit)
    assert adapter.usage.total == 100
    assert len(set(sandboxes)) == 2 and all(not path.exists() for path in sandboxes)


@pytest.mark.parametrize("setting", ["max_run_tokens", "max_tokens_per_task"])
def test_preflight_rejects_one_token_remaining(codex_child, setting: str) -> None:
    children = codex_child()
    adapter = CodexOAuthExtractor(Settings.model_validate({setting: 1}))
    unit = AnalysisUnit(source_type="post", posts=(post("1", TECHNICAL),))
    with pytest.raises(BudgetExceededError, match="prompt"):
        adapter.extract(unit)
    assert len(children) == 0


@pytest.mark.parametrize(
    ("settings", "first_tokens", "second_tokens", "repeat", "match"),
    [
        ({"max_run_tokens": 30000}, 2980, 27500, 1, "run token"),
        ({"max_tokens_per_task": 26000}, 30, 26000, 1, "per-unit token"),
        ({"max_turns": 1}, 30, 30, 2, "per-unit turn"),
    ],
)
def test_streaming_budget_preserves_previous_items(
    repo: PlaybookRepository, codex_child, settings, first_tokens, second_tokens, repeat, match
) -> None:
    repo.upsert_posts([post(str(i), TECHNICAL) for i in range(1, 4)])
    first = codex_output(json.dumps([draft().model_dump()]), tokens=first_tokens)
    overrun = codex_output("[]", tokens=second_tokens)
    children = codex_child(
        codex_script(first),
        codex_script("\n".join([overrun] * repeat), "time.sleep(30)"),
    )
    pipeline = AnalyzePipeline(
        Settings(task_timeout_seconds=5, **settings), repo, AnalyzeMode.CODEX_OAUTH
    )
    with pytest.raises(BudgetExceededError, match=match):
        pipeline.run()
    assert len(children) == 2
    assert children[1].returncode is not None and children[1].returncode < 0
    assert pipeline.summary.usage.total == first_tokens + 20 + repeat * (second_tokens + 20)
    assert [r.evidence_tweet_id for r in repo.list_techniques()] == ["1"]
    assert repo.get_analysis_state("post", "3") is None


def test_second_turn_started_terminates_immediately_without_completion(
    repo: PlaybookRepository, codex_child
) -> None:
    repo.upsert_posts([post("1", TECHNICAL)])
    output = codex_output("[]") + '\n{"type":"turn.started"}'
    children = codex_child(codex_script(output, "time.sleep(30)"))
    pipeline = AnalyzePipeline(
        Settings(task_timeout_seconds=5, max_turns=1), repo, AnalyzeMode.CODEX_OAUTH
    )
    with pytest.raises(BudgetExceededError, match="per-unit turn"):
        pipeline.run()
    assert len(children) == 1
    assert children[0].returncode is not None and children[0].returncode < 0
    assert pipeline.summary.usage.total == 50


def test_streamed_output_overrun_terminates_before_turn_completed(
    repo: PlaybookRepository, codex_child
) -> None:
    repo.upsert_posts([post("1", TECHNICAL)])
    huge = json.dumps(
        {"type": "item.updated", "item": {"type": "agent_message", "text": "x" * 22000}}
    )
    children = codex_child(codex_script(huge, "time.sleep(30)"))
    pipeline = AnalyzePipeline(
        Settings(task_timeout_seconds=5, max_tokens_per_task=26000), repo, AnalyzeMode.CODEX_OAUTH
    )
    with pytest.raises(BudgetExceededError, match="streamed output"):
        pipeline.run()
    assert len(children) == 1
    assert children[0].returncode is not None and children[0].returncode < 0


@pytest.mark.parametrize(
    ("output", "tail", "error", "message", "tokens"),
    [
        ("", "time.sleep(30)", BudgetExceededError, "timed out", 0),
        (
            codex_output("[]") + '\n{"type":"turn.started"}',
            "time.sleep(30)",
            BudgetExceededError,
            "timed out",
            50,
        ),
        ("", "sys.exit(2)", BudgetExceededError, "usage could not be verified", 0),
        (
            '{"type":"error","message":"too many requests"}',
            "time.sleep(30)",
            RateLimitError,
            "rate limited",
            0,
        ),
        (
            "",
            "print('HTTP 429', file=sys.stderr); time.sleep(30)",
            RateLimitError,
            "rate limited",
            0,
        ),
    ],
)
def test_unverified_usage_or_rate_limit_stops_batch(
    repo: PlaybookRepository, codex_child, output, tail, error, message, tokens
) -> None:
    repo.upsert_posts([post("1", TECHNICAL), post("2", TECHNICAL)])
    children = codex_child(codex_script(output, tail))
    pipeline = AnalyzePipeline(Settings(task_timeout_seconds=1), repo, AnalyzeMode.CODEX_OAUTH)
    with pytest.raises(error, match=message):
        pipeline.run()
    assert len(children) == 1 and children[0].returncode is not None
    assert pipeline.summary.usage.total == tokens
    assert pipeline.summary.errors == 1
    assert repo.get_analysis_state("post", "2") is None


def test_rate_limit_cli_renders_partial_summary(repo: PlaybookRepository, codex_child) -> None:
    repo.upsert_posts([post("1", TECHNICAL), post("2", TECHNICAL)])
    first = codex_output(json.dumps([draft().model_dump()]))
    children = codex_child(
        codex_script(first), codex_script('{"type":"turn.failed","error":"quota exceeded"}')
    )
    result = CliRunner().invoke(
        app, ["analyze", "--db-path", str(repo.db.db_path), "--mode", "codex-oauth"]
    )
    assert result.exit_code == 3
    assert "Tokens used" in result.stdout and "rate limited" in result.stderr
    assert len(children) == 2
    assert [r.evidence_tweet_id for r in repo.list_techniques()] == ["1"]


@pytest.mark.parametrize("event_type", ["item.started", "item.completed"])
def test_tool_event_terminates_before_technique_persistence(
    repo: PlaybookRepository, codex_child, event_type: str
) -> None:
    repo.upsert_posts([post("1", TECHNICAL)])
    tool = json.dumps({"type": event_type, "item": {"type": "command_execution"}})
    valid = codex_output(json.dumps([draft().model_dump()]))
    children = codex_child(codex_script(tool + "\n" + valid, "time.sleep(30)"))
    pipeline = AnalyzePipeline(Settings(task_timeout_seconds=5), repo, AnalyzeMode.CODEX_OAUTH)
    with pytest.raises(SandboxViolationError):
        pipeline.run()
    assert len(children) == 1
    assert children[0].returncode is not None and children[0].returncode < 0
    assert pipeline.summary.usage.total == 0
    assert repo.list_techniques() == []
    state = repo.get_analysis_state("post", "1")
    assert state and state.status == "error"


def test_mode_change_and_per_unit_error_retry(repo: PlaybookRepository, codex_child) -> None:
    repo.upsert_posts([post("1", TECHNICAL), post("2", TECHNICAL)])
    AnalyzePipeline(Settings(), repo).run()
    codex_child(
        *(
            codex_script(codex_output(json.dumps([result.model_dump()])))
            for result in (
                draft(evidence_quote="Made up"),
                draft(evidence_tweet_id="2"),
                draft(),
            )
        )
    )
    pipeline = AnalyzePipeline(Settings(), repo, AnalyzeMode.CODEX_OAUTH)
    assert pipeline.run().errors == 1
    failed = repo.get_analysis_state("post", "1")
    succeeded = repo.get_analysis_state("post", "2")
    assert failed and failed.status == "error" and failed.error_message
    assert succeeded and succeeded.status == "ok"
    assert pipeline.run().skipped == 1
    assert pipeline.run().skipped == 2
    assert len(repo.list_techniques()) == 2


def test_replacement_rolls_back_on_storage_failure(repo: PlaybookRepository) -> None:
    article = link("Keep a fixed prompt cache prefix.")
    repo.upsert_link(article)
    AnalyzePipeline(Settings(), repo).run()
    old = repo.list_techniques()[0]
    state = repo.get_analysis_state("link", article.url_hash)
    assert state is not None

    bad = old.model_copy(update={"evidence_tweet_id": "missing"})
    changed = state.model_copy(update={"content_sha256": "new"})
    with pytest.raises(StorageError):
        repo.replace_techniques_for_source("link", article.url_hash, [bad], changed)
    assert repo.list_techniques() == [old]
    assert repo.get_analysis_state("link", article.url_hash) == state


def test_migration_from_v2_preserves_archives(tmp_path: Path) -> None:
    db = Database(tmp_path / "v2.db")
    repo = PlaybookRepository(db)
    with db.connect() as conn:
        conn.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL)"
        )
        for version, name, ddl in MIGRATIONS[:2]:
            conn.executescript(ddl)
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, name))
    repo.upsert_posts([post("1", TECHNICAL)])
    assert db.migrate() == [3]
    assert repo.list_posts_for_analysis()[0].text == TECHNICAL
    assert AnalyzePipeline(Settings(), repo).run().relevant == 1


def test_cli_catalog_exports(tmp_path: Path, repo: PlaybookRepository) -> None:
    repo.upsert_posts([post("1", TECHNICAL)])
    repo.upsert_link(link("Load skills on demand."), tweet_id="1")
    runner = CliRunner()
    command = ["analyze", "--db-path", str(repo.db.db_path), "--handle", "@poteto"]
    out_md = tmp_path / "catalog.md"
    result = runner.invoke(app, [*command, "--export", str(out_md)])
    assert result.exit_code == 0, result.output
    assert "Units scanned" in result.stdout and "Tokens used" in result.stdout
    markdown = out_md.read_text()
    assert TECHNICAL in markdown and "https://x.com/poteto/status/1" in markdown
    assert "https://example.com/agent" in markdown

    out_json = tmp_path / "catalog.json"
    result = runner.invoke(app, [*command, "--export", str(out_json)])
    assert result.exit_code == 0, result.output
    assert "Skipped units" in result.stdout
    data = json.loads(out_json.read_text())
    assert [group["code"] for group in data] == [spec.code for spec in DIMENSIONS]
    assert data[0]["techniques"][0]["evidence_quote"] == TECHNICAL
    assert data[5]["techniques"][0]["source_urls"] == ["https://example.com/agent"]


@pytest.mark.parametrize(
    "text",
    [
        "Use cache hits to measure your browser cache.",
        "Use cache hits to measure your CDN cache.",
        "Use cache hits to measure your Redis cache.",
        "Use cache hits to measure your app cache.",
        "Use cache hits as a performance metric.",
        "Use three subagents in parallel.",
        "Format your newsletter with Markdown headings.",
        "Use Markdown headings for the newsletter about LLMs.",
        "Use Markdown headings for the newsletter about prompts.",
        "Use Markdown headings in your newsletter listing examples of prompts.",
        (
            "Use Markdown headings in your newsletter when taking a closer look "
            "at the prompts readers submitted."
        ),
        "Use Markdown headings for the installation instructions on your website.",
        "Use XML tags in your website.",
    ],
)
def test_taxonomy_exclusions_in_classification_and_extraction(text: str) -> None:
    unit = AnalysisUnit(source_type="post", posts=(post("1", text),))
    assert not RuleRelevanceFilter().classify(unit).matched_dimensions
    assert HeuristicExtractor().extract(unit) == []


def test_short_reply_inherits_llm_context() -> None:
    reply = "Use Markdown headings."
    unit = AnalysisUnit(
        source_type="post",
        posts=(post("1", "This is about organizing LLM system instructions."), post("2", reply)),
    )
    result = RuleRelevanceFilter().classify(unit)
    assert result.is_relevant and result.matched_dimensions == ("prompt_text",)
    techniques = HeuristicExtractor().extract(unit)
    assert [(item.evidence_tweet_id, item.evidence_quote) for item in techniques] == [("2", reply)]


@pytest.mark.parametrize(
    "text",
    [
        (
            "Use Markdown headings to delimit sections of the system prompt "
            "that generates the newsletter."
        ),
        ("Use Markdown headings at the start of the system prompt that generates the newsletter."),
    ],
)
def test_explicit_prompt_formatting_inside_writing_context_is_accepted(text: str) -> None:
    unit = AnalysisUnit(source_type="post", posts=(post("1", text),))
    result = RuleRelevanceFilter().classify(unit)
    assert result.is_relevant and "prompt_text" in result.matched_dimensions
    techniques = HeuristicExtractor().extract(unit)
    assert [item.evidence_quote for item in techniques] == [text]


def test_repost_is_excluded_from_author_thread_and_catalog(
    repo: PlaybookRepository, tmp_path: Path
) -> None:
    repo.upsert_posts(
        [
            post("1", TECHNICAL, conversation_id="1"),
            post("2", "Trim tool schemas.", conversation_id="1"),
        ]
    )
    repo.upsert_link(link("Load skills on demand."), tweet_id="2")
    pipeline = AnalyzePipeline(Settings(), repo)
    pipeline.run()
    assert {record.evidence_tweet_id for record in repo.list_techniques(handle="poteto")} == {
        "1",
        "2",
        None,
    }
    repo.upsert_posts(
        [
            post(
                "2",
                "Trim tool schemas.",
                conversation_id="1",
                is_repost=True,
                raw_json={"author_handle": "other"},
            ),
        ]
    )
    summary = pipeline.run(handle="POTETO")
    assert summary.units_scanned == summary.relevant == 1 and summary.skipped == 0
    assert [record.evidence_tweet_id for record in repo.list_techniques(handle="poteto")] == ["1"]
    assert repo.list_links_for_analysis() == []
    output = tmp_path / "catalog.md"
    pipeline.export_catalog(output, handle="poteto")
    assert "Trim tool schemas" not in output.read_text()
    assert "https://example.com/agent" not in output.read_text()


@pytest.mark.parametrize(
    "advice",
    [
        "Keep the reasoning budget small. Except when analyzing production failures.",
        "Keep the reasoning budget small. If tests fail, increase it.",
    ],
)
def test_qualifier_remains_in_action_and_catalog(
    repo: PlaybookRepository, tmp_path: Path, advice: str
) -> None:
    repo.upsert_posts([post("1", advice)])
    pipeline = AnalyzePipeline(Settings(), repo)
    pipeline.run()
    (record,) = repo.list_techniques()
    assert record.actionable_rule == record.evidence_quote == advice
    output = tmp_path / "catalog.json"
    pipeline.export_catalog(output)
    (item,) = json.loads(output.read_text())[2]["techniques"]
    assert item["actionable_rule"] == item["evidence_quote"] == advice


def test_codex_draft_omitting_qualifier_is_rejected_while_full_quote_exports(
    repo: PlaybookRepository, tmp_path: Path, codex_child
) -> None:
    advice = "Keep the reasoning budget small. Except when analyzing production failures."
    repo.upsert_posts([post("1", advice)])
    truncated_with_period = ExtractedTechniqueDraft(
        dimension="cot_reasoning",
        title="reasoning budget",
        summary="Limit reasoning budget.",
        actionable_rule="Keep the reasoning budget small.",
        evidence_tweet_id="1",
        evidence_quote="Keep the reasoning budget small.",
        confidence=0.9,
    )
    truncated_without_period = truncated_with_period.model_copy(
        update={"evidence_quote": "Keep the reasoning budget small"}
    )
    unconditional_rule = truncated_with_period.model_copy(update={"evidence_quote": advice})
    reversed_rule = truncated_with_period.model_copy(
        update={
            "actionable_rule": "Never use a large reasoning budget.",
            "evidence_quote": advice,
        }
    )
    inverted_exception = truncated_with_period.model_copy(
        update={
            "actionable_rule": (
                "Keep the reasoning budget small only when analyzing production failures."
            ),
            "evidence_quote": advice,
        }
    )
    complete = truncated_with_period.model_copy(
        update={"actionable_rule": advice, "evidence_quote": advice}
    )
    codex_child(
        codex_script(codex_output(json.dumps([truncated_with_period.model_dump()]))),
        codex_script(codex_output(json.dumps([truncated_without_period.model_dump()]))),
        codex_script(codex_output(json.dumps([unconditional_rule.model_dump()]))),
        codex_script(codex_output(json.dumps([reversed_rule.model_dump()]))),
        codex_script(codex_output(json.dumps([inverted_exception.model_dump()]))),
        codex_script(codex_output(json.dumps([complete.model_dump()]))),
    )
    pipeline = AnalyzePipeline(Settings(), repo, AnalyzeMode.CODEX_OAUTH)
    for _ in range(5):
        failed = pipeline.run()
        assert failed.errors == 1 and repo.list_techniques() == []
    succeeded = pipeline.run()
    assert succeeded.errors == 0
    output = tmp_path / "catalog.json"
    pipeline.export_catalog(output)
    (item,) = json.loads(output.read_text())[2]["techniques"]
    assert item["actionable_rule"] == item["evidence_quote"] == advice


def test_grounding_rejects_reversed_comparison_operator_in_qualifier() -> None:
    source = "Keep the reasoning budget small. If retries > 3, increase it!"
    unit = AnalysisUnit(source_type="post", posts=(post("1", source),))
    bad = ExtractedTechniqueDraft(
        dimension="cot_reasoning",
        title="reasoning budget",
        summary="Scale budget on retries.",
        actionable_rule="Keep the reasoning budget small. If retries < 3, increase it!",
        evidence_tweet_id="1",
        evidence_quote=source,
        confidence=0.9,
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(bad, unit)
    punctuation_variant = bad.model_copy(
        update={
            "actionable_rule": "Keep the reasoning budget small. If retries > 3, increase it.",
        }
    )
    assert (
        ground_technique(punctuation_variant, unit).actionable_rule
        == punctuation_variant.actionable_rule
    )
    neg_source = "Keep the reasoning budget small. If !(ready), increase it."
    neg_unit = AnalysisUnit(source_type="post", posts=(post("2", neg_source),))
    neg_bad = bad.model_copy(
        update={
            "evidence_tweet_id": "2",
            "evidence_quote": neg_source,
            "actionable_rule": "Keep the reasoning budget small. If (ready), increase it.",
        }
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(neg_bad, neg_unit)
    neg_good = neg_bad.model_copy(update={"actionable_rule": neg_source})
    assert ground_technique(neg_good, neg_unit).actionable_rule == neg_source
    code_source = "Keep the reasoning budget small. If retries > 3, use `high`!"
    code_unit = AnalysisUnit(source_type="post", posts=(post("3", code_source),))
    code_variant = bad.model_copy(
        update={
            "evidence_tweet_id": "3",
            "evidence_quote": code_source,
            "actionable_rule": "Keep the reasoning budget small. If retries > 3, use `high`.",
        }
    )
    assert ground_technique(code_variant, code_unit).actionable_rule == code_variant.actionable_rule
    shell_source = "Keep the reasoning budget small. If `! test -s output`, retry."
    shell_unit = AnalysisUnit(source_type="post", posts=(post("4", shell_source),))
    shell_bad = bad.model_copy(
        update={
            "evidence_tweet_id": "4",
            "evidence_quote": shell_source,
            "actionable_rule": "Keep the reasoning budget small. If `test -s output`, retry.",
        }
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(shell_bad, shell_unit)
    shell_good = shell_bad.model_copy(update={"actionable_rule": shell_source})
    assert ground_technique(shell_good, shell_unit).actionable_rule == shell_source
    wrapped_source = "Keep the reasoning budget small. If `! test -s\noutput`, retry."
    wrapped_unit = AnalysisUnit(source_type="post", posts=(post("6", wrapped_source),))
    wrapped_bad = bad.model_copy(
        update={
            "evidence_tweet_id": "6",
            "evidence_quote": wrapped_source,
            "actionable_rule": "Keep the reasoning budget small. If `test -s output`, retry.",
        }
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(wrapped_bad, wrapped_unit)
    wrapped_good = wrapped_bad.model_copy(update={"actionable_rule": wrapped_source})
    assert ground_technique(wrapped_good, wrapped_unit).actionable_rule == wrapped_source
    double_tick_source = "Keep the reasoning budget small. If ``! test -s output``, retry."
    double_tick_unit = AnalysisUnit(source_type="post", posts=(post("7", double_tick_source),))
    double_tick_bad = bad.model_copy(
        update={
            "evidence_tweet_id": "7",
            "evidence_quote": double_tick_source,
            "actionable_rule": "Keep the reasoning budget small. If ``test -s output``, retry.",
        }
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(double_tick_bad, double_tick_unit)
    double_tick_good = double_tick_bad.model_copy(update={"actionable_rule": double_tick_source})
    assert (
        ground_technique(double_tick_good, double_tick_unit).actionable_rule == double_tick_source
    )
    blank_line_source = (
        "The delimiter is `.\n \n"
        "Keep the reasoning budget small. If retries > 3, increase it.\n \n"
        "The delimiter is `."
    )
    blank_line_unit = AnalysisUnit(source_type="post", posts=(post("8", blank_line_source),))
    blank_line_bad = bad.model_copy(
        update={
            "evidence_tweet_id": "8",
            "evidence_quote": blank_line_source,
            "actionable_rule": "Keep the reasoning budget small.",
        }
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(blank_line_bad, blank_line_unit)
    blank_line_good = blank_line_bad.model_copy(
        update={"actionable_rule": "Keep the reasoning budget small. If retries > 3, increase it."}
    )
    assert (
        ground_technique(blank_line_good, blank_line_unit).actionable_rule
        == blank_line_good.actionable_rule
    )
    for idx, src in enumerate(
        (
            "```sh\necho a\n````\n\nKeep the reasoning budget small. If retries > 3, increase it.",
            "```sh\r\necho a\r\n```\r\n\r\n"
            "Keep the reasoning budget small. If retries > 3, increase it.",
            "```echo done```\n\nKeep the reasoning budget small. If retries > 3, increase it.",
            "Keep the reasoning budget small.\n```sh\necho a\n```\n\nIf retries > 3, increase it.",
        ),
        start=9,
    ):
        case_unit = AnalysisUnit(source_type="post", posts=(post(str(idx), src),))
        case_bad = bad.model_copy(
            update={
                "evidence_tweet_id": str(idx),
                "evidence_quote": src,
                "actionable_rule": "Keep the reasoning budget small.",
            }
        )
        with pytest.raises(AnalysisError, match="qualifying"):
            ground_technique(case_bad, case_unit)
        case_good = case_bad.model_copy(
            update={
                "actionable_rule": "Keep the reasoning budget small. If retries > 3, increase it."
            }
        )
        assert ground_technique(case_good, case_unit).actionable_rule == case_good.actionable_rule
    fenced_source = (
        "```sh\necho start\n```\n\n"
        "Keep the reasoning budget small. If retries > 3, increase it.\n\n"
        "```sh\necho done\n```"
    )
    fenced_unit = AnalysisUnit(source_type="post", posts=(post("5", fenced_source),))
    fenced_bad = bad.model_copy(
        update={
            "evidence_tweet_id": "5",
            "evidence_quote": fenced_source,
            "actionable_rule": "Keep the reasoning budget small.",
        }
    )
    with pytest.raises(AnalysisError, match="qualifying"):
        ground_technique(fenced_bad, fenced_unit)
    fenced_good = fenced_bad.model_copy(
        update={"actionable_rule": "Keep the reasoning budget small. If retries > 3, increase it."}
    )
    assert ground_technique(fenced_good, fenced_unit).actionable_rule == fenced_good.actionable_rule


@pytest.mark.parametrize("handle", ["@POTETO", None])
def test_catalog_link_sources_and_citing_posts(
    repo: PlaybookRepository, tmp_path: Path, handle: str | None
) -> None:
    own = post("1", "An article.")
    other = post("2", "An article.", handle="other", url="https://x.com/other/status/2")
    repo.upsert_posts([other, own])
    article = link("Load skills on demand.")
    repo.upsert_link(article, tweet_id=other.tweet_id)
    repo.link_post_to_url(own.tweet_id, article.url_hash)
    expected = [own.url] if handle else [own.url, other.url]
    runner = CliRunner()
    command = ["analyze", "--db-path", str(repo.db.db_path)]
    if handle:
        command += ["--handle", handle]
    for suffix in ("md", "json"):
        output = tmp_path / f"catalog.{suffix}"
        result = runner.invoke(app, [*command, "--export", str(output)])
        assert result.exit_code == 0, result.output
        content = output.read_text()
        if suffix == "json":
            (item,) = json.loads(content)[5]["techniques"]
            assert item["source_urls"] == [article.original_url]
            assert item["citing_post_urls"] == expected
        else:
            assert f"[原始来源 1](<{article.original_url}>)" in content
            for i, url in enumerate(expected, 1):
                assert f"[引用贴文 {i}](<{url}>)" in content
            assert (other.url in content) is (handle is None)
