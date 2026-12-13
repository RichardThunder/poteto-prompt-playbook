"""Read public X pages through the documented ego-browser Node.js runtime."""

import json
import re
import subprocess
from pathlib import Path
from uuid import uuid4

import structlog
from pydantic import BaseModel, Field

from playbook.config import Settings
from playbook.exceptions import IngestError, UserHandoffRequiredError
from playbook.ingest.file_source import load_snapshot
from playbook.ingest.models import HANDLE_PATTERN, Snapshot
from playbook.ingest.url_utils import is_x_url, validate_fetch_url
from playbook.storage.models import ThreadDetailQueue

MAX_THREAD_PAGES = 8


class BrowserState(BaseModel):
    task_space_id: int = Field(ge=0)


class BacklogCheckpoint(BaseModel):
    watermark: str | None
    archived_ids: set[str]
    scroll_depths: dict[str, int]
    feed_watermarks: dict[str, str | None] = Field(default_factory=dict)
    pending_feed_heads: dict[str, str] = Field(default_factory=dict)


def _read_state[T: BaseModel](path: Path, model: type[T]) -> T | None:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise IngestError(f"Cannot read ingest state from {path.name}.") from exc


def _write_state(path: Path, state: BaseModel) -> None:
    temporary = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(state.model_dump_json(), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        raise IngestError(f"Cannot save ingest state to {path.name}.") from exc
    finally:
        temporary.unlink(missing_ok=True)


_SPACE = r"""
const spaceId = config.taskSpaceId;
const entry = spaceId === null
  ? undefined : (await listTaskSpaces()).find((space) => space.id === spaceId);
if (!entry && config.finishOnly) {
  console.log(JSON.stringify({ status: "ok" }));
  return;
}
const task = !entry ? await taskSpace(config.taskName)
  : entry.ownership === "user" ? await claimTaskSpace(spaceId)
  : entry.ownership === "agentDelegatedToUser" ? await takeOverTaskSpace(spaceId)
  : await taskSpace(spaceId);
console.log(JSON.stringify({ status: "space_open", taskSpaceId: task.spaceId }));
"""

_PAGE = r"""
const managed = (await task.pages())[0];
const tab = managed ? null : (await task.tabs())[0];
const page = managed ?? (tab ? await task.adopt(tab.page) : await task.newPage());
const lockSelector = [
  '[data-testid="icon-lock"]', 'svg[aria-label*="Protected" i]',
  'svg[aria-label*="受保护"]', 'svg[aria-label*="保護"]', 'svg[aria-label*="非公開"]',
].join(", ");
class GateError extends Error {}
const checkGate = async (profile = false) => {
  const state = await page.evaluate(({ profile, lockSelector }) => {
    const visible = (selector) => [...document.querySelectorAll(selector)]
      .some((element) => element.getClientRects().length > 0);
    if (/^\/(?:i\/flow\/(?:login|signup|challenge)|account\/access|login|challenge)(?:\/|$)/
        .test(location.pathname) ||
        visible("input[type=password], input[autocomplete=one-time-code], " +
                "iframe[src*='captcha'], iframe[src*='challenges.cloudflare.com']") ||
        /^(just a moment|attention required)/i.test(document.title) ||
        visible("[role=dialog] a[href='/login']")) return "verification";
    if (visible("[data-testid=UserProtectedNotice]") ||
        (profile && [...document.querySelectorAll(
          '[data-testid="UserName"], [data-testid="UserProfileHeader_Items"]'
        )].some((header) => !header.closest('article') && header.querySelector(lockSelector)))) {
      return "protected";
    }
    if (!document.querySelector("[data-testid=tweet]") &&
        visible("[data-testid=loginButton]") &&
        /log in to (?:continue|see|view)/i.test(document.body?.innerText ?? "")) {
      return "verification";
    }
    return null;
  }, { profile, lockSelector });
  if (state === "protected") {
    console.log(JSON.stringify({ status: "protected" }));
    throw new GateError("Protected account");
  }
  if (state === "verification") {
    try {
      await task.handOff();
    } catch (error) {
      throw new GateError("Could not hand off X verification", { cause: error });
    }
    console.log(JSON.stringify({ status: "handoff_required", taskSpaceId: task.spaceId }));
    return true;
  }
  return false;
};
const load = async (url, selector, profile = false) => {
  try {
    await page.goto(url, { timeout: 15000 });
  } catch (error) {
    if (await checkGate(profile)) return false;
    throw error;
  }
  if (await checkGate(profile)) return false;
  try {
    await page.waitForSelector(selector, { timeout: 10000 });
  } catch {
    if (await checkGate(profile)) return false;
    throw Error("Expected X content did not load");
  }
  return !(await checkGate(profile));
};
"""

_TIMELINE = (
    _SPACE
    + _PAGE
    + r"""
const fs = await import("node:fs/promises");
const profile = "https://x.com/" + config.handle;
const readRows = () => page.evaluate(({ handle, lockSelector }) => {
  const status = (href) => {
    if (!href) return null;
    const url = new URL(href, location.href);
    if (url.origin !== location.origin) return null;
    return url.pathname.match(/^\/([a-z0-9_]{1,15})\/status\/(\d+)(?:\/|$)/i);
  };
  const tweetSelector = 'article[data-testid="tweet"]';
  const terminal = '[data-testid="emptyState"], [data-testid="timelineEnd"]';
  const tweetNodes = [...document.querySelectorAll(tweetSelector)];
  const sections = [...document.querySelectorAll("section[aria-labelledby]")];
  const rows = tweetNodes.flatMap((article) => {
    const time = article.querySelector("a[href*='/status/'] time");
    const ownLink = time?.closest("a");
    const match = status(ownLink?.href);
    if (!match) return [];
    const [, author, id] = match;
    const authorHandle = author.toLowerCase();
    const quote = [...article.querySelectorAll('[data-testid="quoteTweet"], [role=link]')]
      .find((candidate) => !candidate.contains(ownLink) &&
        (candidate.matches('[data-testid="quoteTweet"]') ||
          candidate.querySelector("a[href*='/status/']") || candidate.querySelector(lockSelector)));
    if (article.querySelector('[data-testid="UserName"]')?.querySelector(lockSelector) ||
        [...article.querySelectorAll(lockSelector)].some((lock) => !quote?.contains(lock))) {
      return [];
    }
    const text = [...article.querySelectorAll('[data-testid="tweetText"]')]
      .find((element) => !quote?.contains(element));
    const social = article.querySelector('[data-testid="socialContext"]');
    const label = [social?.textContent, social?.getAttribute("aria-label"),
      ...[...(social?.querySelectorAll("[aria-label]") ?? [])]
        .map((element) => element.getAttribute("aria-label"))].join(" ");
    const quoteId = quote?.querySelector(lockSelector) ? null :
      article.getAttribute("data-quoted-tweet-id") ??
      status(quote?.querySelector("a[href*='/status/']")?.href)?.[2] ?? null;
    const reply = article.querySelector('[data-testid="replyingTo"]');
    const replyTo = status(reply?.querySelector("a[href*='/status/']")?.href)?.[2] ?? null;
    const selfReply = [...(reply?.querySelectorAll("a[href]") ?? [])].some((anchor) =>
      new URL(anchor.href).pathname.toLowerCase() === "/" + handle);
    const threadId = [...article.querySelectorAll("a[href*='/status/']")].find((anchor) =>
      !quote?.contains(anchor) && /show this thread|显示此对话|顯示此對話|スレッド/i
        .test(anchor.innerText))?.href;
    const links = [...article.querySelectorAll("a[href]")].flatMap((anchor) => {
      if (quote?.contains(anchor)) return [];
      const url = new URL(anchor.href);
      const internal = url.hostname === location.hostname && !url.pathname.includes("/article/");
      return /^https?:$/.test(url.protocol) && !internal ? [url.href] : [];
    });
    return [{
      tweet_id: id, url: ownLink.href, text: text?.innerText ?? "",
      created_at: time.dateTime || null,
      conversation_id: article.getAttribute("data-conversation-id"),
      quoted_tweet_id: quoteId,
      is_pinned: /\bpinned\b|置[顶頂]|固定/i.test(label) ||
        !!social?.querySelector('[data-testid="icon-pin"]'),
      is_reply: !!reply ||
        /\breplying to\b/i.test(article.innerText.split(text?.innerText || "\0")[0]),
      is_repost: authorHandle !== handle || /\b(reposted|retweeted)\b|[转轉][帖贴貼发發]|リポスト/i
        .test(label) || !!social?.querySelector('[data-testid="icon-retweet"]'),
      links, raw_json: { author_handle: authorHandle },
      replyTo, selfReply, section: sections.indexOf(article.closest("section[aria-labelledby]")),
      threadId: status(threadId)?.[2] ?? null,
      hasSocialContext: !!label.trim() || !!social?.querySelector('[data-testid="icon-retweet"]'),
      inPrimary: !!article.closest('[data-testid="primaryColumn"]'),
    }];
  });
  const loading = [...document.querySelectorAll('[role="progressbar"]')]
    .some((node) => node.getClientRects().length > 0);
  const exhausted = [...document.querySelectorAll(terminal)].some((node) =>
    node.getClientRects().length > 0 && !!node.closest('[data-testid="primaryColumn"]') &&
    (node.matches('[data-testid="timelineEnd"]') || tweetNodes.length === 0));
  return { rows, exhausted: exhausted && !loading, loading };
}, { handle: config.handle, lockSelector });

const posts = new Map();
const archived = new Set(config.archivedTweetIds);
const resolvedSeeds = new Map();
const extraThreadSeeds = new Map();
let originals = 0;
const aboveWatermark = (id, watermark) => !watermark || BigInt(id) > BigInt(watermark);
const add = (row, enrichment = false) => {
  const existing = posts.get(row.tweet_id);
  if (existing) {
    existing.conversation_id ??= row.conversation_id;
    existing.threadId ??= row.threadId;
    return true;
  }
  if (!enrichment && archived.has(row.tweet_id)) {
    if (!row.is_repost) {
      if (row.conversation_id) resolvedSeeds.set(row.tweet_id, row.conversation_id);
      if (row.threadId) extraThreadSeeds.set(row.tweet_id, row.threadId);
    }
    return true;
  }
  if (!enrichment && !row.is_pinned && !row.is_repost && originals >= config.maxPosts) {
    return false;
  }
  if (!row.is_pinned && !row.is_repost) originals++;
  posts.set(row.tweet_id, row);
  return true;
};
const scan = async (name, url, watermark) => {
  const header = ':is([data-testid="UserName"], [data-testid="UserProfileHeader_Items"])' +
    ':not(article *) >> nth=0';
  if (!await load(url, header, true)) return null;
  const ready = 'article[data-testid="tweet"], [data-testid="emptyState"], ' +
    '[data-testid="timelineEnd"] >> nth=0';
  try {
    await page.waitForSelector(ready, { timeout: 10000 });
  } catch {
    if (await checkGate(true)) return null;
    throw Error("Expected X content did not load");
  }
  const seen = new Set();
  let oldStreak = 0;
  let head = null;
  const maxScrolls = config.maxScrolls + (config.scrollDepths[name] ?? 0);
  for (let depth = 0; depth <= maxScrolls; depth++) {
    if (await checkGate(true)) return null;
    const { rows, exhausted, loading } = await readRows();
    const seenBefore = seen.size;
    for (const row of rows) {
      if (!row.inPrimary || seen.has(row.tweet_id)) continue;
      // Replies can display other authors as context without a repost indicator.
      if (name === "replies" && row.is_repost && !row.hasSocialContext) continue;
      seen.add(row.tweet_id);
      const collected = posts.get(row.tweet_id);
      if (!row.is_repost) {
        if (collected) {
          collected.conversation_id ??= row.conversation_id;
          collected.threadId ??= row.threadId;
        } else if (archived.has(row.tweet_id)) {
          if (row.conversation_id) resolvedSeeds.set(row.tweet_id, row.conversation_id);
          if (row.threadId) extraThreadSeeds.set(row.tweet_id, row.threadId);
        }
      }
      if (!row.is_pinned && !row.is_repost && !aboveWatermark(row.tweet_id, watermark)) {
        if (++oldStreak >= 2) return { watermark: true, depth, head };
        continue;
      }
      if (!row.is_pinned && !row.is_repost) oldStreak = 0;
      if (!add(row)) return { depth, head };
      if (!row.is_pinned && !row.is_repost &&
          (head === null || BigInt(row.tweet_id) > BigInt(head))) {
        head = row.tweet_id;
      }
    }
    if (exhausted) return { exhausted: true, depth, head };
    if (depth === maxScrolls) {
      return { depth, head, stalled: loading || seen.size === seenBefore };
    }
    if (depth === 0) {
      const point = await page.evaluate(() => {
        const column = document.querySelector('[data-testid="primaryColumn"]');
        const box = column?.getBoundingClientRect();
        if (!box || box.left >= innerWidth || box.right <= 0) return null;
        return [(Math.max(0, box.left) + Math.min(innerWidth, box.right)) / 2, innerHeight / 2];
      });
      if (point) await page.mouse.move(...point, { label: "Target public profile timeline" });
    }
    await page.mouse.wheel(0, 700, { label: "Scroll public profile timeline" });
    await new Promise((resolve) => setTimeout(resolve, 800));
  }
};
const feeds = {};
feeds.posts = await scan("posts", profile, config.feedWatermarks.posts);
if (!feeds.posts) return;
if (config.includeReplies) {
  feeds.replies = await scan("replies", profile + "/with_replies", config.feedWatermarks.replies);
  if (!feeds.replies) return;
}

const pendingThreads = new Map(config.pendingThreads.map((target) => [target.tweet_id, target]));
if (config.expandThreads) {
  for (const row of posts.values()) {
    if (row.is_repost || (!row.threadId && (!row.is_reply || row.conversation_id))) continue;
    const id = row.threadId ?? row.tweet_id;
    if (!pendingThreads.has(id)) {
      pendingThreads.set(id, { tweet_id: id, seed_ids: [], attempts: 0 });
    }
    const detail = pendingThreads.get(id);
    detail.expand_thread ||= !!row.threadId;
    const seeds = detail.seed_ids;
    if (!seeds.includes(row.tweet_id)) seeds.push(row.tweet_id);
  }
  for (const [seedId, threadId] of extraThreadSeeds.entries()) {
    if (!pendingThreads.has(threadId)) {
      pendingThreads.set(threadId, { tweet_id: threadId, seed_ids: [], attempts: 0 });
    }
    const detail = pendingThreads.get(threadId);
    detail.expand_thread = true;
    if (!detail.seed_ids.includes(seedId)) detail.seed_ids.push(seedId);
  }
  let visited = 0;
  for (const detail of [...pendingThreads.values()]) {
    if (visited >= config.maxThreadPages) break;
    const target = detail.tweet_id;
    if (!detail.expand_thread && detail.seed_ids.length === 1 && detail.seed_ids[0] === target &&
        posts.get(target)?.conversation_id) {
      pendingThreads.delete(target);
      continue;
    }
    visited++;
    const targetSelector = 'article[data-testid="tweet"] a[href$="/status/' + target + '"] time';
    try {
      if (!await load(profile + "/status/" + target, targetSelector)) return;
      const { rows } = await readRows();
      const focal = rows.findIndex((row) => row.tweet_id === target && row.inPrimary);
      if (focal < 0) throw Error("Missing public thread target");
      // The primary column renders the ancestor chain above the focused status.
      const section = rows[focal].section;
      const ancestors = rows.slice(0, focal + 1).filter((row) =>
        row.inPrimary && row.section === section);
      const first = ancestors[0];
      const root = rows[focal].conversation_id ??
        ancestors.find((row) => row.conversation_id)?.conversation_id ??
        (!first.is_reply ? first.tweet_id : null);
      if (!root) throw Error("Missing conversation root");

      const members = new Set([...ancestors.map((row) => row.tweet_id), ...detail.seed_ids]);
      for (const row of rows) {
        if (!row.inPrimary || !(row.conversation_id === root || members.has(row.tweet_id) ||
            (row.replyTo && members.has(row.replyTo)) ||
            (section >= 0 && row.section === section && row.selfReply))) continue;
        members.add(row.tweet_id);
        if (row.is_repost) continue;
        const known = posts.get(row.tweet_id);
        if (known) known.conversation_id = root;
        else if (aboveWatermark(row.tweet_id, config.newestTweetId) || !ancestors.includes(row)) {
          add({ ...row, conversation_id: root }, true);
        }
      }
      for (const id of detail.seed_ids) {
        if (posts.has(id)) posts.get(id).conversation_id = root;
        resolvedSeeds.set(id, root);
      }
      pendingThreads.delete(target);
    } catch (error) {
      if (error instanceof GateError) throw error;
      // Keep untouched targets ahead of failed targets on the next run.
      pendingThreads.delete(target);
      if (++detail.attempts < config.maxThreadAttempts) pendingThreads.set(target, detail);
      console.log(JSON.stringify({
        status: "thread_detail_failed", tweetId: target, attempt: detail.attempts,
        retry: pendingThreads.has(target),
      }));
    }
  }
}
const results = Object.values(feeds);
await fs.writeFile(config.outputPath, JSON.stringify({
  handle: config.handle,
  posts: [...posts.values()].map(
    ({ replyTo, selfReply, section, threadId, inPrimary, hasSocialContext, ...row }) => row),
  reached_watermark: results.every((feed) => feed.watermark),
  feed_exhausted: results.every((feed) => feed.exhausted),
  feed_covered: results.every((feed) => feed.watermark || feed.exhausted),
  feed_head_ids: Object.fromEntries(
    Object.entries(feeds).filter(([, feed]) => feed.head !== null)
      .map(([name, feed]) => [name, feed.head])),
  pending_thread_targets: [...pendingThreads.values()],
  resolved_thread_seeds: Object.fromEntries(resolvedSeeds),
  stalled: results.some((feed) => feed.stalled),
  scroll_depths: Object.fromEntries(
    Object.entries(feeds).map(([name, feed]) => [name, feed.depth])),
}), "utf8");
console.log(JSON.stringify({ status: "ok" }));
"""
)

_RENDERED_PAGE = (
    _SPACE
    + _PAGE
    + r"""
const selector = '[data-testid="articleRichTextView"]';
if (!await load(config.url, selector)) return;
const html = await page.evaluate(({ selector, lockSelector }) => {
  if (!["x.com", "www.x.com", "twitter.com", "www.twitter.com"].includes(location.hostname)) {
    return null;
  }
  const primary = document.querySelector('[data-testid="primaryColumn"]');
  if (primary?.querySelector('[data-testid="UserName"]')?.querySelector(lockSelector)) return null;
  return document.querySelector(selector)?.outerHTML;
}, { selector, lockSelector });
console.log(JSON.stringify({ status: "ok", html }));
"""
)

_FINISH = (
    _SPACE
    + r"""
if (entry) await task.finish({ keep: [] });
console.log(JSON.stringify({ status: "ok" }));
"""
)


def build_timeline_script(
    handle: str,
    newest_tweet_id: str | None,
    max_posts: int,
    max_scrolls: int,
    output_path: Path,
    incremental: bool,
    *,
    task_space_id: int | None = None,
    include_replies: bool = True,
    expand_threads: bool = True,
    max_thread_pages: int = MAX_THREAD_PAGES,
    checkpoint: BacklogCheckpoint | None = None,
    thread_queue: ThreadDetailQueue | None = None,
    feed_watermarks: dict[str, str | None] | None = None,
    extra_archived_ids: set[str] | None = None,
) -> str:
    if re.fullmatch(HANDLE_PATTERN, handle) is None:
        raise IngestError("Use an X handle of 1-15 letters, digits, or underscores.")
    watermarks = {"posts": newest_tweet_id, "replies": newest_tweet_id} | (feed_watermarks or {})
    archived_ids = (checkpoint.archived_ids if checkpoint else set()) | (
        extra_archived_ids or set()
    )
    config = {
        "handle": handle,
        "newestTweetId": newest_tweet_id
        if incremental and re.fullmatch(r"[0-9]+", newest_tweet_id or "")
        else None,
        "feedWatermarks": {
            name: value if incremental and re.fullmatch(r"[0-9]+", value or "") else None
            for name, value in watermarks.items()
        },
        "maxPosts": max_posts,
        "maxScrolls": max_scrolls,
        "outputPath": str(output_path.resolve()),
        "taskName": f"Playbook X timeline @{handle}",
        "taskSpaceId": task_space_id,
        "includeReplies": include_replies,
        "expandThreads": expand_threads,
        "maxThreadPages": max_thread_pages,
        "maxThreadAttempts": 3,
        "pendingThreads": [target.model_dump() for target in thread_queue.targets]
        if thread_queue
        else [],
        "archivedTweetIds": sorted(archived_ids),
        "scrollDepths": checkpoint.scroll_depths if checkpoint else {},
    }
    return _wrap_script(config, _TIMELINE)


def _wrap_script(config: dict[str, object], body: str) -> str:
    return f"const config = {json.dumps(config)};\nawait (async () => {{\n{body}\n}})();"


class EgoBrowserSource:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._state_path: Path | None = None
        self._space_id: int | None = None

    def _remember_space(self, space_id: int) -> None:
        self._space_id = space_id
        if self._state_path is not None:
            _write_state(self._state_path, BrowserState(task_space_id=space_id))

    def finish(self) -> None:
        if self._space_id is None:
            return
        self._run(_wrap_script({"taskSpaceId": self._space_id, "finishOnly": True}, _FINISH))
        if self._state_path is not None:
            self._state_path.unlink(missing_ok=True)
        self._space_id = None

    def _run(self, script: str, *, extra_timeout: float = 0) -> dict[str, object]:
        try:
            result = subprocess.run(
                [self._settings.ego_browser_bin, "nodejs"],
                input=script,
                capture_output=True,
                text=True,
                timeout=self._settings.task_timeout_seconds + extra_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            if exc.stdout:
                stdout = (
                    exc.stdout.decode(errors="replace")
                    if isinstance(exc.stdout, bytes)
                    else exc.stdout
                )
                self._process_markers(stdout)
            raise IngestError("ego-browser timed out while reading X.") from exc
        except OSError as exc:
            raise IngestError(
                "Could not launch ego-browser. Check PLAYBOOK_EGO_BROWSER_BIN."
            ) from exc

        marker = self._process_markers(result.stdout)
        if result.returncode == 0 and marker is not None:
            return marker
        raise IngestError("ego-browser did not finish reading X. Check the timeline in Ego Lite.")

    def _process_markers(self, stdout: str) -> dict[str, object] | None:
        success = None
        for line in stdout.splitlines():
            try:
                marker = json.loads(line)
            except ValueError:
                continue
            if not isinstance(marker, dict):
                continue
            status = marker.get("status")
            space = marker.get("taskSpaceId")
            if status in {"space_open", "handoff_required"} and type(space) is int:
                self._remember_space(space)
            if status == "protected":
                raise IngestError("Protected X account. Public posts only.")
            if status == "handoff_required":
                context = f" in TaskSpace {space}" if type(space) is int else ""
                raise UserHandoffRequiredError(
                    f"Complete X login or verification{context} in Ego Lite."
                )
            if status == "thread_detail_failed":
                structlog.get_logger().warning(
                    "thread_detail_failed",
                    tweet_id=marker.get("tweetId"),
                    attempt=marker.get("attempt"),
                    retry=marker.get("retry"),
                )
            if status == "ok":
                success = marker
        return success

    def fetch(
        self,
        handle: str,
        watermark: str | None,
        max_posts: int,
        incremental: bool,
        *,
        max_scrolls: int = 30,
        checkpoint: BacklogCheckpoint | None = None,
        thread_queue: ThreadDetailQueue | None = None,
        feed_watermarks: dict[str, str | None] | None = None,
        extra_archived_ids: set[str] | None = None,
    ) -> Snapshot:
        if re.fullmatch(HANDLE_PATTERN, handle) is None:
            raise IngestError("Use an X handle of 1-15 letters, digits, or underscores.")
        raw_dir = self._settings.raw_dir.resolve()
        self._state_path = raw_dir / f"{handle}.browser_state.json"
        state = _read_state(self._state_path, BrowserState)
        self._space_id = state.task_space_id if state else None
        destination = raw_dir / f"{handle}-{uuid4().hex}.json"
        script = build_timeline_script(
            handle,
            watermark,
            max_posts,
            max_scrolls,
            destination,
            incremental,
            task_space_id=self._space_id,
            checkpoint=checkpoint,
            thread_queue=thread_queue,
            feed_watermarks=feed_watermarks,
            extra_archived_ids=extra_archived_ids,
        )
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise IngestError("Cannot create the raw snapshot directory.") from exc
        # Replaying a deep prefix must not hit a fixed process timeout before it
        # reaches the first new page. Navigation and each selector wait are bounded.
        replay_scrolls = sum(checkpoint.scroll_depths.values()) if checkpoint else 0
        extra_timeout = (replay_scrolls + 2 * max(0, max_scrolls - 30)) * 2
        # Detail navigation and selector waits can each consume their full timeout.
        self._run(script, extra_timeout=extra_timeout + MAX_THREAD_PAGES * 25)
        return load_snapshot(destination, handle)

    def read_rendered_page(self, url: str) -> str:
        """Read an X article with Ego Lite when browser rendering is requested."""
        try:
            normalized = validate_fetch_url(url)
        except ValueError as exc:
            raise IngestError("Expected a valid X page URL.") from exc
        if not is_x_url(normalized):
            raise IngestError("The rendered reader accepts only X URLs.")
        result = self._run(
            _wrap_script(
                {
                    "url": normalized,
                    "taskSpaceId": self._space_id,
                    "taskName": "Playbook X article",
                },
                _RENDERED_PAGE,
            )
        )
        html = result.get("html")
        if not isinstance(html, str) or not html.strip():
            raise IngestError("The rendered X page has no readable article body.")
        return html
