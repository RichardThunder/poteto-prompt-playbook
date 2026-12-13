"""Offline acceptance tests for the ingest path."""

import json
import re
import shutil
import ssl
import subprocess
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpcore
import httpx
import pytest
import respx
from typer.testing import CliRunner

from playbook.cli import app
from playbook.config import Settings
from playbook.exceptions import IngestError, UserHandoffRequiredError
from playbook.ingest import EgoBrowserSource, IngestPipeline, IngestSource
from playbook.ingest.ego_browser import build_timeline_script
from playbook.ingest.link_fetcher import LinkFetcher
from playbook.ingest.models import RawTweet, Snapshot
from playbook.ingest.url_utils import classify_url, extract_links, normalize_url
from playbook.storage import Database, FetchCursor, PlaybookRepository, hash_url


@pytest.fixture
def context(tmp_path: Path) -> tuple[Settings, PlaybookRepository, Path]:
    settings = Settings(db_path=tmp_path / "test.db", raw_dir=tmp_path / "raw")
    database = Database(settings.db_path)
    database.migrate()
    return settings, PlaybookRepository(database), tmp_path / "snapshot.json"


def _post(tweet_id: str, **fields: object) -> RawTweet:
    return RawTweet.model_validate(
        {
            "tweet_id": tweet_id,
            "text": "Post text",
            "url": f"https://x.com/poteto/status/{tweet_id}",
            **fields,
        }
    )


def _seed_browser_cursors(
    repo: PlaybookRepository,
    handle: str,
    posts_newest: str | None,
    replies_newest: str | None = None,
) -> None:
    repo.upsert_cursor(
        FetchCursor(source="ego-browser", handle=handle, newest_tweet_id=posts_newest)
    )
    repo.upsert_cursor(
        FetchCursor(source="ego-browser:posts", handle=handle, newest_tweet_id=posts_newest)
    )
    repo.upsert_cursor(
        FetchCursor(source="ego-browser:replies", handle=handle, newest_tweet_id=replies_newest)
    )


def _write(path: Path, *posts: RawTweet) -> None:
    path.write_text(
        json.dumps({"handle": "poteto", "posts": [post.model_dump() for post in posts]}),
        encoding="utf-8",
    )


@respx.mock
async def test_file_incremental_is_idempotent_with_pinned_and_quoted(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    pipeline = IngestPipeline(settings, repo)
    repo.upsert_cursor(FetchCursor(source="file", handle="poteto", newest_tweet_id="99"))
    _write(
        path,
        _post("19", is_pinned=True),
        _post("99"),
        _post("98"),
        _post(
            "100",
            conversation_id="70",
            quoted_tweet_id="88",
            is_reply=True,
            text="See https://docs.example.com/guide",
        ),
    )
    route = respx.get("https://docs.example.com/guide").respond(
        text="Guide", headers={"content-type": "text/plain"}
    )
    first = await pipeline.run("poteto", IngestSource.FILE, input_path=path)
    cursor = repo.get_cursor("file", "poteto")
    second = await pipeline.run("poteto", IngestSource.FILE, input_path=path)
    assert first.posts_new == 2
    assert second.posts_new == 0
    assert first.newest_tweet_id == second.newest_tweet_id == "100"
    assert repo.get_cursor("file", "poteto") == cursor
    assert repo.counts()["posts"] == 2
    assert repo.counts()["links"] == route.call_count == 1
    reply = next(post for post in repo.list_posts() if post.is_reply)
    assert (reply.conversation_id, reply.quoted_tweet_id) == ("70", "88")


@respx.mock
async def test_redirect_canonical_dedup_and_markdown(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    _write(
        path,
        _post("100", text="Read (https://t.co/Abc)."),
        _post(
            "101",
            raw_json={
                "entities": {
                    "urls": [
                        {
                            "url": "https://t.co/Def",
                            "expanded_url": "https://GitHub.com/example/code/?utm_campaign=x#anchor",
                        }
                    ]
                }
            },
        ),
    )
    respx.get("https://t.co/Abc").respond(
        302, headers={"location": "https://GITHUB.com/example/code/?utm_campaign=x#demo"}
    )
    content = respx.get("https://github.com/example/code/?utm_campaign=x").respond(
        html="<title>Guide</title><nav>Noise</nav><article><h1>Heading</h1>"
        '<ul><li><a href="/example/code/issues">Issues</a></li></ul>'
        '<pre><code class="language-python">x = 1\nprint(x)</code></pre></article>'
    )
    pipeline = IngestPipeline(settings, repo)
    first = await pipeline.run("poteto", IngestSource.FILE, input_path=path, skip_links=True)
    assert first.links_skipped == 2
    assert len(repo.list_links()) == 2
    result = await pipeline.run("poteto", IngestSource.FILE, input_path=path)
    assert result.links_ok == 1
    (link,) = repo.list_links()
    assert link.url_hash == hash_url("https://github.com/example/code/")
    assert link.link_type == "github"
    assert link.title == "Guide"
    assert link.content_sha256
    markdown = link.content_markdown or ""
    assert "# Heading" in markdown
    assert "* [Issues](https://github.com/example/code/issues)" in markdown
    assert "```python\nx = 1\nprint(x)\n```" in markdown
    assert "Noise" not in markdown
    assert repo.list_links_for_post("100") == repo.list_links_for_post("101") == [link]
    count = content.call_count
    assert count == 1
    reused = await pipeline.run("poteto", IngestSource.FILE, input_path=path, incremental=False)
    assert reused.links_skipped == 1
    assert content.call_count == count
    await pipeline.run("poteto", IngestSource.FILE, input_path=path, refresh_links=True)
    assert content.call_count == count + 1


@respx.mock
async def test_failure_isolation_and_retry_after(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    urls = {name: f"https://example.com/{name}" for name in ("gone", "server", "timeout", "busy")}
    _write(path, _post("20", links=[*urls.values(), "https://example.com:broken/"]))
    gone = respx.get(urls["gone"]).respond(404)
    server = respx.get(urls["server"]).respond(500)
    timeout = respx.get(urls["timeout"]).mock(side_effect=httpx.ReadTimeout)
    busy = respx.get(urls["busy"]).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "7"}),
            httpx.Response(200, text="# Markdown", headers={"content-type": "text/markdown"}),
        ]
    )
    with patch("playbook.ingest.link_fetcher.asyncio.sleep", new_callable=AsyncMock) as sleep:
        result = await IngestPipeline(settings, repo).run(
            "poteto", IngestSource.FILE, input_path=path
        )
    assert result.links_ok == 1
    assert result.links_failed == 4
    assert result.newest_tweet_id == "20"
    assert (gone.call_count, server.call_count, timeout.call_count, busy.call_count) == (1, 3, 3, 2)
    sleep.assert_any_await(7)
    links = {link.original_url: link for link in repo.list_links_for_post("20")}
    assert links[urls["gone"]].http_status == 404
    assert links[urls["server"]].http_status == 500
    assert links[urls["timeout"]].http_status is None
    assert links[urls["timeout"]].error_message == "ReadTimeout"
    assert links[urls["busy"]].content_markdown == "# Markdown"
    assert links["https://example.com:broken/"].fetch_status == "error"


def test_url_normalization_and_types() -> None:
    assert normalize_url("HTTPS://EXAMPLE.COM:443/post/?s=1&t=2&utm_x=y&tag=x#abc") == (
        "https://example.com/post/?s=1&t=2&tag=x"
    )
    assert classify_url("https://gist.githubusercontent.com/a/b/raw") == "github"
    assert classify_url("https://github.com/a/b/pull/1") == "github"
    assert classify_url("https://example.com/blog/a") == "blog"
    assert classify_url("https://example.com/docs/a") == "docs"
    assert classify_url("https://x.com/i/article/200") == "x_article"
    assert classify_url("https://example.com/a") == "other"


@respx.mock
async def test_browser_renders_direct_and_redirected_x_article_once(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, _ = context
    url = "https://x.com/i/article/200"
    short = "https://t.co/article"
    redirect = respx.get(short).respond(302, headers={"location": f"{url}?utm_source=x"})
    snapshot = Snapshot(posts=[_post("100", links=[url]), _post("101", links=[short])])
    with (
        patch.object(EgoBrowserSource, "fetch", return_value=snapshot),
        patch.object(
            EgoBrowserSource,
            "read_rendered_page",
            return_value='<div data-testid="articleRichTextView"><h1>Guide</h1>'
            '<a href="/poteto">Author</a></div>',
        ) as render,
    ):
        result = await IngestPipeline(settings, repo).run("poteto", IngestSource.EGO_BROWSER)
    render.assert_called_once_with(url)
    assert redirect.call_count == 1
    assert result.links_ok == 1
    (link,) = repo.list_links()
    markdown = "# Guide\n\n[Author](https://x.com/poteto)"
    assert link.resolved_url == url
    assert (link.fetch_status, link.link_type) == ("ok", "x_article")
    assert link.content_markdown == markdown
    assert link.content_sha256 == sha256(markdown.encode()).hexdigest()
    assert repo.list_links_for_post("100") == repo.list_links_for_post("101") == [link]


@pytest.mark.parametrize("handoff", [False, True])
@respx.mock
async def test_browser_rendered_errors_isolate_or_propagate(
    context: tuple[Settings, PlaybookRepository, Path], handoff: bool
) -> None:
    settings, repo, _ = context
    bad = "https://x.com/i/article/200"
    good = "https://x.com/i/article/201"
    error = UserHandoffRequiredError("TaskSpace 7") if handoff else IngestError("Unavailable")

    def render(url: str) -> str:
        if url == bad:
            raise error
        return "<article><p>Readable</p></article>"

    snapshot = Snapshot(posts=[_post("100", links=[bad, good])])
    with (
        patch.object(EgoBrowserSource, "fetch", return_value=snapshot),
        patch.object(EgoBrowserSource, "read_rendered_page", side_effect=render) as reader,
    ):
        pipeline = IngestPipeline(settings, repo)
        if handoff:
            with pytest.raises(UserHandoffRequiredError, match="TaskSpace 7"):
                await pipeline.run("poteto", IngestSource.EGO_BROWSER)
            reader.assert_called_once_with(bad)
            assert repo.get_cursor("ego-browser", "poteto") is None
            assert not repo.list_links()
            return
        result = await pipeline.run("poteto", IngestSource.EGO_BROWSER)
    assert result.links_failed == result.links_ok == 1
    links = {link.resolved_url: link for link in repo.list_links()}
    assert (links[bad].fetch_status, links[bad].error_message) == ("error", "Unavailable")
    assert links[good].content_markdown == "Readable"


@respx.mock
async def test_file_source_requires_explicit_rendered_reader(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    url = "https://x.com/i/article/200"
    _write(path, _post("100", links=[url]))
    with patch.object(EgoBrowserSource, "read_rendered_page") as browser_reader:
        result = await IngestPipeline(settings, repo).run(
            "poteto", IngestSource.FILE, input_path=path
        )
        browser_reader.assert_not_called()
    assert result.links_failed == 1
    reader = AsyncMock(return_value="<article>Readable</article>")
    result = await IngestPipeline(settings, repo, rendered_reader=reader).run(
        "poteto", IngestSource.FILE, input_path=path
    )
    reader.assert_awaited_once_with(url)
    assert result.links_ok == 1


async def test_pinned_post_survives_cap_and_reposts_do_not_set_cursor(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    _write(
        path,
        _post("5", is_pinned=True),
        _post("10", is_repost=True),
        _post("20"),
        _post("30", is_repost=True),
    )
    result = await IngestPipeline(settings, repo).run(
        "poteto", IngestSource.FILE, input_path=path, max_posts=1, skip_links=True
    )
    assert result.posts_new == 4
    assert (result.oldest_tweet_id, result.newest_tweet_id) == ("20", "20")
    assert {post.tweet_id for post in repo.list_posts()} == {"5", "10", "20", "30"}


def _script_config(script: str) -> dict[str, object]:
    line = script.splitlines()[0].removeprefix("const config = ").removesuffix(";")
    return json.loads(line)


def test_ego_script_builder_and_subprocess(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, _, _ = context
    built = build_timeline_script("poteto", "100", 10, 5, Path("relative.json"), True)
    expected_config = {
        "handle": "poteto",
        "newestTweetId": "100",
        "maxPosts": 10,
        "maxScrolls": 5,
        "outputPath": str(Path("relative.json").resolve()),
        "taskSpaceId": None,
        "includeReplies": True,
        "expandThreads": True,
    }
    assert all(_script_config(built)[key] == value for key, value in expected_config.items())
    assert 'await import("node:fs/promises")' in built
    assert "process.env" not in built
    assert not re.search(r"\.(locator|getByRole|route)\(", built)
    assert "await task.handOff()" in built
    assert "await takeOverTaskSpace(spaceId)" in built
    source = EgoBrowserSource(settings)

    def browser_run(
        args: list[str], *, input: str, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        assert args == [settings.ego_browser_bin, "nodejs"]
        assert kwargs == {
            "capture_output": True,
            "text": True,
            "timeout": settings.task_timeout_seconds + 8 * 25,
            "check": False,
        }
        output = _script_config(input)["outputPath"]
        assert isinstance(output, str)
        destination = Path(output)
        assert destination.parent == settings.raw_dir.resolve()
        _write(destination, _post("101", conversation_id="95", quoted_tweet_id="17"))
        return subprocess.CompletedProcess(args, 0, '{"status":"ok"}\n', "")

    with patch("playbook.ingest.ego_browser.subprocess.run", side_effect=browser_run):
        snapshot = source.fetch("poteto", "100", 10, True)
    assert snapshot.posts[0].conversation_id == "95"
    with (
        patch(
            "playbook.ingest.ego_browser.subprocess.run",
            return_value=subprocess.CompletedProcess(
                [], 0, 'browser status\n{"status":"handoff_required","taskSpaceId":7}\n', ""
            ),
        ),
        pytest.raises(UserHandoffRequiredError, match="TaskSpace 7"),
    ):
        source.fetch("poteto", "100", 10, True)


async def test_capped_browser_run_holds_watermark(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="100"))
    _write(path, _post("90", is_pinned=True), _post("200"))
    with patch("playbook.ingest.ego_browser.load_snapshot") as browser_snapshot:
        from playbook.ingest.file_source import load_snapshot

        browser_snapshot.return_value = load_snapshot(path, "poteto")
        with patch("playbook.ingest.ego_browser.EgoBrowserSource._run"):
            result = await IngestPipeline(settings, repo).run(
                "poteto", IngestSource.EGO_BROWSER, max_posts=2, skip_links=True
            )
    assert result.cursor_deferred
    assert result.newest_tweet_id == "100"
    assert result.posts_new == 2


def test_file_cli_end_to_end(tmp_path: Path) -> None:
    snapshot = tmp_path / "snapshot.json"
    path = tmp_path / "cli.db"
    _write(snapshot, _post("205", text="See https://example.com/article"))
    runner = CliRunner()
    arguments = ["ingest", "--source", "file", "--input", str(snapshot), "--db-path", str(path)]
    with respx.mock as router:
        router.get("https://example.com/article").respond(html="<main><p>Article</p></main>")
        result = runner.invoke(app, arguments)
    assert result.exit_code == 0, result.output
    assert "205" in result.stdout and "Posts new" in result.stdout
    assert PlaybookRepository(Database(path)).counts()["links"] == 1
    assert runner.invoke(app, ["ingest", "--source", "file"]).exit_code == 2
    assert runner.invoke(app, [*arguments, "--max-posts", "0"]).exit_code == 2


@respx.mock
async def test_redirect_to_required_trailing_slash(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    _write(path, _post("10", links=["https://example.com/docs"]))
    respx.get("https://example.com/docs").respond(301, headers={"Location": "/docs/"})
    destination = respx.get("https://example.com/docs/").respond(
        html='<article><a href="start">Start</a></article>'
    )
    result = await IngestPipeline(settings, repo).run("poteto", IngestSource.FILE, input_path=path)
    assert result.links_ok == destination.call_count == 1
    (link,) = repo.list_links()
    assert link.resolved_url == "https://example.com/docs/"
    assert link.content_markdown == "[Start](https://example.com/docs/start)"


async def test_invalid_snapshot_row_holds_cursor_until_repaired(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    repo.upsert_cursor(FetchCursor(source="file", handle="poteto", newest_tweet_id="9"))
    posts = [_post("11").model_dump(), {"tweet_id": "10"}]
    path.write_text(json.dumps(posts), encoding="utf-8")
    pipeline = IngestPipeline(settings, repo)
    result = await pipeline.run("poteto", IngestSource.FILE, input_path=path, skip_links=True)
    assert result.posts_invalid == result.posts_new == 1
    assert result.cursor_deferred and result.newest_tweet_id == "9"
    _write(path, _post("11"), _post("10"))
    retry = await pipeline.run("poteto", IngestSource.FILE, input_path=path, skip_links=True)
    assert retry.posts_new == 1
    assert retry.newest_tweet_id == "11"


@respx.mock
async def test_meaningful_search_params_and_raw_fetch_url(
    context: tuple[Settings, PlaybookRepository, Path],
) -> None:
    settings, repo, path = context
    first = "https://example.com/search/?s=prompt&t=1&utm_source=x"
    second = "https://example.com/search/?s=tools&t=1"
    routes = [respx.get(url).respond(html="<article>Result</article>") for url in (first, second)]
    _write(path, _post("101", links=[first + "#section", second]))
    pipeline = IngestPipeline(settings, repo)
    assert (await pipeline.run("poteto", IngestSource.FILE, input_path=path)).links_ok == 2
    assert [route.call_count for route in routes] == [1, 1]
    assert {link.url_hash for link in repo.list_links()} == {
        hash_url("https://example.com/search/?s=prompt&t=1"),
        hash_url(second),
    }
    assert normalize_url("https://x.com/i/article/1?s=20&t=abc") == "https://x.com/i/article/1"


@pytest.mark.parametrize("private_ip", ["127.0.0.1", "10.0.0.1", "::1", None])
async def test_dns_validation_at_connect_time(
    context: tuple[Settings, PlaybookRepository, Path], private_ip: str | None
) -> None:
    settings, _, _ = context
    public = "8.8.8.8"
    shortener = "1.1.1.1"
    connected: list[str] = []
    tls_names: list[str | None] = []
    requests: list[bytes] = []

    async def resolver(host: str, port: int) -> list[str]:
        assert port == 443
        if host == "t.co":
            return [shortener]
        if host == "public.example":
            return [public]
        assert host in {"direct.example", "redirect.example"}
        if private_ip is None:
            raise OSError("test DNS failure")
        return [public, private_ip]  # Reject the entire answer before dialing even the public IP.

    class Stream(httpcore.AsyncNetworkStream):
        def __init__(self, ip: str) -> None:
            self.ip = ip

        async def read(
            self,
            max_bytes: int,
            timeout: float | None = None,  # noqa: ASYNC109
        ) -> bytes:
            if self.ip == shortener:
                return (
                    b"HTTP/1.1 302 Found\r\nLocation: https://redirect.example/path\r\n"
                    b"Content-Length: 0\r\nConnection: close\r\n\r\n"
                )
            return (
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                b"Content-Length: 2\r\nConnection: close\r\n\r\nOK"
            )

        async def write(
            self,
            buffer: bytes,
            timeout: float | None = None,  # noqa: ASYNC109
        ) -> None:
            requests.append(buffer)

        async def aclose(self) -> None:
            pass

        async def start_tls(
            self,
            ssl_context: ssl.SSLContext,
            server_hostname: str | None = None,
            timeout: float | None = None,  # noqa: ASYNC109
        ) -> httpcore.AsyncNetworkStream:
            assert ssl_context.check_hostname
            tls_names.append(server_hostname)
            return self

        def get_extra_info(self, info: str) -> object:
            return None

    backend = AsyncMock(spec=httpcore.AsyncNetworkBackend)

    async def connect(host: str, port: int, *args: object) -> Stream:
        connected.append(host)
        return Stream(host)

    backend.connect_tcp.side_effect = connect
    post = _post(
        "101",
        links=[
            "https://direct.example/",
            "https://t.co/abc",
            "https://public.example/",
        ],
    ).to_post("poteto")
    results = await LinkFetcher(settings, resolver=resolver, network_backend=backend).fetch(
        extract_links(post), {}, False
    )
    direct, redirected, good = [link for link, _ in results]
    assert direct.fetch_status == redirected.fetch_status == "error"
    assert redirected.domain == "redirect.example"
    assert good.fetch_status == "ok" and good.content_markdown == "OK"
    assert sorted(connected) == sorted([public, shortener])
    assert set(tls_names) == {"t.co", "public.example"}
    assert any(b"Host: public.example\r\n" in request for request in requests)


@pytest.fixture
def ego_dom(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, object], list[dict[str, object]]]:
    node = shutil.which("node")
    assert node is not None, "Node.js is required for offline Ego script tests"
    prelude = (Path(__file__).parent / "fixtures" / "ego_dom.mjs").read_text()
    scenario: dict[str, object] = {}
    events: list[dict[str, object]] = []
    run_node = subprocess.run

    def browser_run(
        args: list[str], *, input: str, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        assert args[-1] == "nodejs"
        code = f"const fixture = {json.dumps(scenario)};\n{prelude}\n{input}"
        result = run_node(
            [node, "--input-type=module"], input=code, capture_output=True, text=True, timeout=10
        )
        events.extend(json.loads(line) for line in result.stdout.splitlines())
        if result.returncode and not any(event.get("status") == "protected" for event in events):
            assert "Expected X content did not load" in result.stderr, result.stderr
        return result

    monkeypatch.setattr("playbook.ingest.ego_browser.subprocess.run", browser_run)
    return scenario, events


async def test_replies_thread_details_and_protected_cards(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    root = {"id": "201", "threadId": "201", "protectedQuote": True}
    reply = {"id": "202", "replyTo": "201"}
    scenario["pages"] = {
        "/poteto": {
            "frames": [
                {
                    "end": True,
                    "rows": [
                        {"id": "3", "social": "置顶"},
                        {"id": "4", "author": "Other", "social": "リポスト"},
                        {"id": "5", "social": "转发"},
                        {"id": "6", "author": "Private", "social": "转帖", "protected": True},
                        root,
                    ],
                }
            ]
        },
        "/poteto/with_replies": {"frames": [{"end": True, "rows": [root, reply]}]},
        "/poteto/status/201": {
            "frames": [
                {
                    "rows": [
                        root,
                        reply,
                        {"id": "203", "replyTo": "202"},
                        {"id": "204"},
                    ]
                }
            ]
        },
    }
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="100"))
    summary = await IngestPipeline(settings, repo).run(
        "poteto", IngestSource.EGO_BROWSER, max_posts=2, skip_links=True
    )
    assert summary.newest_tweet_id == "201"
    assert [e["visit"] for e in events if "visit" in e] == [
        "/poteto",
        "/poteto/with_replies",
        "/poteto/status/201",
    ]
    posts = {post.tweet_id: post for post in repo.list_posts()}
    assert set(posts) == {"3", "4", "5", "201", "202", "203"}
    assert posts["3"].is_pinned
    assert posts["4"].is_repost and posts["4"].raw_json["author_handle"] == "other"
    assert posts["5"].is_repost
    assert posts["201"].quoted_tweet_id is None and posts["201"].text == "Public text"
    assert not repo.list_links()
    assert {posts[key].conversation_id for key in ("201", "202", "203")} == {"201"}


def test_visible_protected_profile_aborts_before_snapshot(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, _, _ = context
    scenario, events = ego_dom
    scenario["pages"] = {
        "/poteto": {"protected": True, "frames": [{"rows": [{"id": "101"}]}]},
    }
    with pytest.raises(IngestError, match="Protected X account"):
        EgoBrowserSource(settings).fetch("poteto", "100", 10, True)
    assert not list(settings.raw_dir.glob("poteto-*.json"))
    assert {"finished": True} not in events


async def test_stale_dom_then_backlog_resume_promotes_pending_newest(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    head = {"rows": [{"id": "105"}]}
    scenario["pages"] = {
        "/poteto": {
            "frames": [
                head,
                head,
                {**head, "loading": True},
                {"rows": [{"id": "104"}]},
                {"rows": [{"id": "103"}]},
                {"rows": [{"id": "100"}, {"id": "99"}]},
            ]
        },
        "/poteto/with_replies": {"frames": [{"end": True}]},
    }
    _seed_browser_cursors(repo, "poteto", "100")
    pipeline = IngestPipeline(settings, repo)
    stalled = await pipeline.run(
        "poteto", IngestSource.EGO_BROWSER, max_posts=2, max_scrolls=2, skip_links=True
    )
    assert stalled.cursor_deferred and stalled.newest_tweet_id == "100"
    capped = await pipeline.run(
        "poteto", IngestSource.EGO_BROWSER, max_posts=1, max_scrolls=4, skip_links=True
    )
    assert capped.cursor_deferred and capped.newest_tweet_id == "100"
    assert capped.posts_new == 1
    checkpoint = settings.raw_dir / "poteto.backlog.json"
    assert json.loads(checkpoint.read_text())["pending_feed_heads"] == {"posts": "105"}
    complete = await pipeline.run(
        "poteto", IngestSource.EGO_BROWSER, max_posts=1, max_scrolls=2, skip_links=True
    )
    assert complete.posts_new == 1 and not complete.cursor_deferred
    assert complete.newest_tweet_id == "105"
    assert {post.tweet_id for post in repo.list_posts()} == {"105", "104", "103"}
    assert not checkpoint.exists()


@pytest.mark.parametrize("article_present", [True, False])
async def test_handoff_resumes_same_space_for_timeline_and_article(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
    article_present: bool,
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    url = "https://x.com/i/article/50"
    scenario["pages"] = {
        "/poteto": {"frames": [{"end": True, "rows": [{"id": "105", "link": url}]}]},
        "/poteto/with_replies": {"frames": [{"end": True}]},
        "/i/article/50": (
            {"article": '<div data-testid="articleRichTextView">True article</div>'}
            if article_present
            else {}
        ),
        "/i/flow/login": {},
    }
    scenario["initialGate"] = True
    pipeline = IngestPipeline(settings, repo)
    with pytest.raises(UserHandoffRequiredError, match="TaskSpace 42"):
        await pipeline.run("poteto", IngestSource.EGO_BROWSER)
    state = settings.raw_dir / "poteto.browser_state.json"
    assert json.loads(state.read_text())["task_space_id"] == 42
    assert {"handedOff": True} in events and {"finished": True} not in events
    del scenario["initialGate"]
    scenario["ownership"] = "agentDelegatedToUser"
    scenario["unmanaged"] = True
    await pipeline.run("poteto", IngestSource.EGO_BROWSER)
    assert {"tookOver": 42} in events and {"adopted": True} in events
    assert {"opened": "Playbook X article"} not in events
    assert {"waited": '[data-testid="articleRichTextView"]'} in events
    (link,) = repo.list_links()
    if article_present:
        assert link.content_markdown == "True article" and link.fetch_status == "ok"
        assert events.count({"finished": True}) == 1 and not state.exists()
    else:
        assert link.content_markdown is None and link.fetch_status == "error"
        assert {"finished": True} not in events and state.exists()


async def test_thread_enrichment_does_not_advance_feed_watermark(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    root = {"id": "110", "threadId": "110"}
    pages = {
        "/poteto": {"frames": [{"end": True, "rows": [root]}]},
        "/poteto/with_replies": {"frames": [{"end": True}]},
        "/poteto/status/110": {"frames": [{"rows": [root, {"id": "130", "replyTo": "110"}]}]},
    }
    scenario["pages"] = pages
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="100"))
    pipeline = IngestPipeline(settings, repo)
    first = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert not first.cursor_deferred and first.newest_tweet_id == "110"
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "130"}

    pages["/poteto"] = {"frames": [{"end": True, "rows": [{"id": "120"}, root]}]}
    second = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert second.posts_new == 1 and second.newest_tweet_id == "120"
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "120", "130"}


def test_backlog_replays_attempted_depth_with_identical_scroll_budget(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    head = {"rows": [{"id": "110"}]}
    scenario["pages"] = {
        "/poteto": {
            "frames": [
                head,
                head,
                head,
                {"rows": [{"id": "105"}]},
                {"rows": [{"id": "100"}, {"id": "99"}]},
            ],
        },
        "/poteto/with_replies": {"frames": [{"end": True}]},
    }
    _seed_browser_cursors(repo, "poteto", "100")
    monkeypatch.setenv("PLAYBOOK_RAW_DIR", str(settings.raw_dir))
    runner = CliRunner()
    args = [
        "ingest",
        "--handle",
        "poteto",
        "--max-scrolls",
        "2",
        "--skip-links",
        "--db-path",
        str(settings.db_path),
    ]
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    assert "Watermark held" in first.output
    watermark = repo.get_cursor("ego-browser", "poteto")
    assert watermark is not None and watermark.newest_tweet_id == "100"
    checkpoint = settings.raw_dir / "poteto.backlog.json"
    assert json.loads(checkpoint.read_text())["scroll_depths"]["posts"] == 2

    second = runner.invoke(app, args)
    assert second.exit_code == 0, second.output
    assert "Watermark held" not in second.output
    watermark = repo.get_cursor("ego-browser", "poteto")
    assert watermark is not None and watermark.newest_tweet_id == "110"
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "105"}
    assert not checkpoint.exists()


@pytest.mark.parametrize("failure", ["navigationError", "selectorError"])
async def test_thread_detail_failure_preserves_feeds_and_queues_retry(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
    failure: str,
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    pages = {
        "/poteto": {"frames": [{"end": True, "rows": [{"id": "110", "threadId": "90"}]}]},
        "/poteto/with_replies": {
            "frames": [{"end": True, "rows": [{"id": "112", "replyTo": "91"}]}],
        },
        "/poteto/status/90": {failure: True},
        "/poteto/status/112": {"frames": [{"rows": [{"id": "112", "conversationId": "91"}]}]},
    }
    scenario["pages"] = pages
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="100"))
    pipeline = IngestPipeline(settings, repo)
    first = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert first.posts_new == 2 and first.newest_tweet_id == "110"
    (snapshot,) = settings.raw_dir.glob("poteto-*.json")
    assert {row["tweet_id"] for row in json.loads(snapshot.read_text())["posts"]} == {"110", "112"}
    (target,) = repo.get_thread_detail_queue("poteto").targets
    assert (target.tweet_id, target.seed_ids, target.attempts) == ("90", ["110"], 1)
    assert target.expand_thread
    assert [event["visit"] for event in events if "visit" in event][-2:] == [
        "/poteto/status/90",
        "/poteto/status/112",
    ]
    assert {post.tweet_id: post.conversation_id for post in repo.list_posts()} == {
        "110": None,
        "112": "91",
    }

    pages["/poteto/status/90"] = {"frames": [{"rows": [{"id": "90"}]}]}
    await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert not repo.get_thread_detail_queue("poteto").targets
    assert {post.tweet_id: post.conversation_id for post in repo.list_posts()} == {
        "110": "90",
        "112": "91",
    }


async def test_posts_and_replies_resume_from_their_own_watermarks(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    pages = {
        "/poteto": {"frames": [{"end": True, "rows": [{"id": "110"}]}]},
        "/poteto/with_replies": {"frames": [{"end": True, "rows": [{"id": "130"}]}]},
    }
    scenario["pages"] = pages
    pipeline = IngestPipeline(settings, repo)
    first = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert not first.cursor_deferred and first.newest_tweet_id == "110"
    for feed, expected in {"posts": "110", "replies": "130"}.items():
        cursor = repo.get_cursor(f"ego-browser:{feed}", "poteto")
        assert cursor is not None and cursor.newest_tweet_id == expected

    pages["/poteto"] = {"frames": [{"end": True, "rows": [{"id": "120"}, {"id": "110"}]}]}
    second = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert second.posts_fetched == second.posts_new == 1
    assert second.newest_tweet_id == "120"
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "120", "130"}


@pytest.mark.parametrize("capped", [False, True])
def test_replay_browser_snapshots_preserves_feed_bound_and_respects_import_cap(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
    capped: bool,
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    root = {"id": "110", "threadId": "110"}
    pages = {
        "/poteto": {"frames": [{"end": True, "rows": [root]}]},
        "/poteto/with_replies": {"frames": [{"end": True}]},
        "/poteto/status/110": {"frames": [{"rows": [root, {"id": "130", "replyTo": "110"}]}]},
    }
    scenario["pages"] = pages
    browser = EgoBrowserSource(settings)
    browser.fetch("poteto", None, 100, True)
    (first,) = settings.raw_dir.glob("poteto-*.json")
    payload = json.loads(first.read_text())
    assert payload["feed_covered"] and payload["feed_head_ids"] == {"posts": "110"}
    pages["/poteto"] = {"frames": [{"end": True, "rows": [{"id": "120"}, root]}]}
    browser.fetch("poteto", "110", 100, True)
    (second,) = set(settings.raw_dir.glob("poteto-*.json")) - {first}
    browser.finish()

    runner = CliRunner()
    args = [
        "ingest",
        "--handle",
        "poteto",
        "--source",
        "file",
        "--skip-links",
        "--db-path",
        str(settings.db_path),
    ]
    if capped:
        result = runner.invoke(app, [*args, "--input", str(first), "--max-posts", "1"])
        assert result.exit_code == 0, result.output
        cursor = repo.get_cursor("file", "poteto")
        assert cursor is not None and cursor.newest_tweet_id is None
        assert {post.tweet_id for post in repo.list_posts()} == {"110"}

    result = runner.invoke(app, [*args, "--input", str(first)])
    assert result.exit_code == 0, result.output
    cursor = repo.get_cursor("file", "poteto")
    assert cursor is not None and cursor.newest_tweet_id == "110"
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "130"}

    result = runner.invoke(app, [*args, "--input", str(second)])
    assert result.exit_code == 0, result.output
    cursor = repo.get_cursor("file", "poteto")
    assert cursor is not None and cursor.newest_tweet_id == "120"
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "120", "130"}


async def test_detail_navigation_timeout_on_login_hands_off_without_continuing(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    scenario["pages"] = {
        "/poteto": {
            "frames": [
                {
                    "end": True,
                    "rows": [
                        {"id": "110", "threadId": "110"},
                        {"id": "111", "threadId": "111"},
                    ],
                }
            ],
        },
        "/poteto/with_replies": {"frames": [{"end": True}]},
        "/poteto/status/110": {"redirect": "/i/flow/login", "navigationError": True},
        "/poteto/status/111": {"frames": [{"rows": [{"id": "111"}]}]},
    }
    with pytest.raises(UserHandoffRequiredError, match="TaskSpace 42"):
        await IngestPipeline(settings, repo).run(
            "poteto", IngestSource.EGO_BROWSER, skip_links=True
        )
    assert [event["visit"] for event in events if "visit" in event] == [
        "/poteto",
        "/poteto/with_replies",
        "/poteto/status/110",
    ]
    assert events[-2:] == [
        {"handedOff": True},
        {"status": "handoff_required", "taskSpaceId": 42},
    ]


async def test_explicit_thread_expands_even_with_known_conversation(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    root = {"id": "110", "threadId": "110", "conversationId": "110"}
    scenario["pages"] = {
        "/poteto": {"frames": [{"end": True, "rows": [root]}]},
        "/poteto/with_replies": {"frames": [{"end": True}]},
        "/poteto/status/110": {"frames": [{"rows": [root, {"id": "130", "replyTo": "110"}]}]},
    }
    await IngestPipeline(settings, repo).run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert {"visit": "/poteto/status/110"} in events
    assert {post.tweet_id: post.conversation_id for post in repo.list_posts()} == {
        "110": "110",
        "130": "110",
    }
    assert not repo.get_thread_detail_queue("poteto").targets


async def test_thread_detail_queue_drains_after_feed_cursor_advances(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    replies = [{"id": str(110 + index), "replyTo": str(90 + index)} for index in range(9)]
    pages = {
        "/poteto": {"frames": [{"end": True}]},
        "/poteto/with_replies": {"frames": [{"end": True, "rows": replies}]},
        **{
            f"/poteto/status/{reply['id']}": {
                "frames": [{"rows": [{**reply, "conversationId": reply["replyTo"]}]}],
            }
            for reply in replies
        },
    }
    pages["/poteto/status/118"]["frames"][0]["rows"].append({"id": "119", "replyTo": "118"})
    scenario["pages"] = pages
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="100"))
    pipeline = IngestPipeline(settings, repo)
    first = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert not first.cursor_deferred and first.newest_tweet_id == "118"
    assert sum(post.conversation_id is not None for post in repo.list_posts()) == 8
    (target,) = repo.get_thread_detail_queue("poteto").targets
    assert (target.tweet_id, target.attempts) == ("118", 0)
    assert not target.expand_thread
    assert {"visit": "/poteto/status/118"} not in events

    events.clear()
    second = await pipeline.run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert second.posts_new == 1 and second.newest_tweet_id == "118"
    posts = {post.tweet_id: post for post in repo.list_posts()}
    assert posts["118"].conversation_id == posts["119"].conversation_id == "98"
    assert [event["visit"] for event in events if "/status/" in str(event.get("visit"))] == [
        "/poteto/status/118",
    ]
    assert not repo.get_thread_detail_queue("poteto").targets


async def test_legacy_shared_cursor_upgrade_rescans_and_archives_missed_posts(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    # Legacy DB: only shared cursor exists (Replies hit 130 while Posts stopped at 110).
    repo.upsert_posts(
        [_post("110").to_post("poteto"), _post("130", is_reply=True).to_post("poteto")]
    )
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="130"))
    scenario["pages"] = {
        "/poteto": {
            "frames": [{"end": True, "rows": [{"id": "140"}, {"id": "120"}, {"id": "110"}]}],
        },
        "/poteto/with_replies": {
            "frames": [{"end": True, "rows": [{"id": "130", "conversationId": "90"}]}],
        },
    }
    result = await IngestPipeline(settings, repo).run(
        "poteto", IngestSource.EGO_BROWSER, skip_links=True
    )
    assert not result.cursor_deferred
    assert result.posts_new == 2
    assert {post.tweet_id for post in repo.list_posts()} == {"110", "120", "130", "140"}
    posts_cursor = repo.get_cursor("ego-browser:posts", "poteto")
    replies_cursor = repo.get_cursor("ego-browser:replies", "poteto")
    assert posts_cursor is not None and posts_cursor.newest_tweet_id == "140"
    assert replies_cursor is not None and replies_cursor.newest_tweet_id == "130"


async def test_explicit_thread_link_on_second_feed_still_expands(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    scenario["pages"] = {
        "/poteto": {
            "frames": [{"end": True, "rows": [{"id": "110", "conversationId": "110"}]}],
        },
        "/poteto/with_replies": {
            "frames": [
                {
                    "end": True,
                    "rows": [{"id": "110", "conversationId": "110", "threadId": "110"}],
                }
            ],
        },
        "/poteto/status/110": {
            "frames": [
                {
                    "rows": [
                        {"id": "110", "conversationId": "110"},
                        {"id": "120", "replyTo": "110"},
                    ]
                }
            ],
        },
    }
    await IngestPipeline(settings, repo).run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert {"visit": "/poteto/status/110"} in events
    assert {post.tweet_id: post.conversation_id for post in repo.list_posts()} == {
        "110": "110",
        "120": "110",
    }


async def test_file_replay_applies_resolved_thread_seeds_on_empty_posts_snapshot(
    context: tuple[Settings, PlaybookRepository, Path],
    tmp_path: Path,
) -> None:
    settings, repo, _ = context
    first_snap = tmp_path / "snap1.json"
    second_snap = tmp_path / "snap2.json"
    first_snap.write_text(
        json.dumps(
            {
                "handle": "poteto",
                "posts": [_post("110", is_reply=True).model_dump()],
                "feed_covered": True,
                "feed_head_ids": {"replies": "110"},
            }
        ),
        encoding="utf-8",
    )
    second_snap.write_text(
        json.dumps(
            {
                "handle": "poteto",
                "posts": [],
                "feed_covered": True,
                "feed_head_ids": {},
                "resolved_thread_seeds": {"110": "90"},
            }
        ),
        encoding="utf-8",
    )
    pipeline = IngestPipeline(settings, repo)
    await pipeline.run("poteto", IngestSource.FILE, input_path=first_snap, skip_links=True)
    assert repo.list_posts()[0].conversation_id is None
    await pipeline.run("poteto", IngestSource.FILE, input_path=second_snap, skip_links=True)
    assert repo.list_posts()[0].conversation_id == "90"


async def test_duplicate_thread_link_preserved_below_second_feed_watermark(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    _seed_browser_cursors(repo, "poteto", posts_newest="100", replies_newest="130")
    scenario["pages"] = {
        "/poteto": {
            "frames": [{"end": True, "rows": [{"id": "110"}, {"id": "100"}, {"id": "99"}]}],
        },
        "/poteto/with_replies": {
            "frames": [
                {
                    "end": True,
                    "rows": [{"id": "110", "threadId": "110"}, {"id": "100"}],
                }
            ],
        },
        "/poteto/status/110": {
            "frames": [{"rows": [{"id": "110"}, {"id": "120", "replyTo": "110"}]}],
        },
    }
    await IngestPipeline(settings, repo).run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert {"visit": "/poteto/status/110"} in events
    assert {post.tweet_id: post.conversation_id for post in repo.list_posts()} == {
        "110": "110",
        "120": "110",
    }


async def test_legacy_rescan_preserves_conversation_id_for_archived_reply(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, _ = ego_dom
    repo.upsert_posts([_post("110", is_reply=True).to_post("poteto")])
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="130"))
    scenario["pages"] = {
        "/poteto": {"frames": [{"end": True}]},
        "/poteto/with_replies": {
            "frames": [{"end": True, "rows": [{"id": "110", "conversationId": "90"}]}],
        },
    }
    await IngestPipeline(settings, repo).run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    posts = {post.tweet_id: post for post in repo.list_posts()}
    assert posts["110"].conversation_id == "90"


async def test_mixed_cursor_rescan_preserves_archived_conversation_and_thread_link(
    context: tuple[Settings, PlaybookRepository, Path],
    ego_dom: tuple[dict[str, object], list[dict[str, object]]],
) -> None:
    settings, repo, _ = context
    scenario, events = ego_dom
    repo.upsert_posts([_post("110", is_reply=True).to_post("poteto")])
    repo.upsert_cursor(FetchCursor(source="ego-browser", handle="poteto", newest_tweet_id="130"))
    repo.upsert_cursor(
        FetchCursor(source="ego-browser:replies", handle="poteto", newest_tweet_id="130")
    )
    scenario["pages"] = {
        "/poteto": {"frames": [{"end": True, "rows": [{"id": "110"}]}]},
        "/poteto/with_replies": {
            "frames": [
                {
                    "end": True,
                    "rows": [
                        {"id": "110", "conversationId": "90", "threadId": "110"},
                        {"id": "100"},
                    ],
                }
            ],
        },
        "/poteto/status/110": {
            "frames": [
                {
                    "rows": [
                        {"id": "110", "conversationId": "90"},
                        {"id": "120", "replyTo": "110"},
                    ]
                }
            ],
        },
    }
    await IngestPipeline(settings, repo).run("poteto", IngestSource.EGO_BROWSER, skip_links=True)
    assert {"visit": "/poteto/status/110"} in events
    posts = {post.tweet_id: post for post in repo.list_posts()}
    assert posts["110"].conversation_id == "90"
    assert posts["120"].conversation_id == "90"
