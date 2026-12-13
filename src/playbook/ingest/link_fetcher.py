"""Bounded asynchronous retrieval and Markdown extraction for public links."""

import asyncio
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from typing import cast
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx
from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

from playbook.config import Settings
from playbook.exceptions import IngestError, UserHandoffRequiredError
from playbook.ingest.models import ExtractedLink
from playbook.ingest.network import (
    PublicHTTPTransport,
    Resolver,
    UnsafeDestinationError,
    resolve_addresses,
)
from playbook.ingest.url_utils import classify_url, is_x_url, normalize_url, validate_fetch_url
from playbook.storage import LinkRecord, hash_url, utc_now_iso

_MAX_ATTEMPTS = 3
_MAX_REDIRECTS = 10
_MAX_BODY_BYTES = 4 * 1024 * 1024

type RequestResult = tuple[httpx.Response | None, int | None, str]
type RenderedReader = Callable[[str], Awaitable[str]]


def _retry_delay(attempt: int, retry_after: str | None) -> float:
    delay = 2**attempt + random.uniform(0, 0.5)
    if retry_after:
        try:
            seconds = (
                int(retry_after)
                if retry_after.isdecimal()
                else (parsedate_to_datetime(retry_after) - datetime.now(UTC)).total_seconds()
            )
        except (ValueError, TypeError, OverflowError):
            return delay
        return max(delay, seconds)
    return delay


def _language(element: object) -> str:
    if isinstance(element, Tag):
        code = element.code or element
        classes = code.get_attribute_list("class")
        for value in classes:
            if isinstance(value, str) and value.startswith("language-"):
                return value.removeprefix("language-")
    return ""


def extract_content(response: httpx.Response) -> tuple[str | None, str]:
    """Convert readable HTML or preserve plain-text and Markdown responses."""
    mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime in {"text/plain", "text/markdown", "text/x-markdown"}:
        body = response.text.strip()
        if not body or "\x00" in body:
            raise ValueError("Empty or invalid text content")
        return None, body
    if mime not in {"text/html", "application/xhtml+xml", ""}:
        raise ValueError("Unsupported content type")
    return extract_html_markdown(response.text, str(response.url))


def extract_html_markdown(html: str, base_url: str) -> tuple[str | None, str]:
    """Extract article Markdown and resolve links against the source page."""
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    for element in soup.select("script, style, noscript, nav, footer, aside, form, [hidden]"):
        element.decompose()
    main = (
        soup.select_one("[data-testid='articleRichTextView']")
        or soup.find("article")
        or soup.select_one("main, [role='main']")
        or soup.body
    )
    if main is None:
        raise ValueError("Missing readable article body")
    for anchor in main.find_all("a", href=True):
        href = urljoin(base_url, str(anchor.get("href")))
        if urlsplit(href).scheme in {"http", "https"}:
            anchor["href"] = href
        else:
            del anchor["href"]
    body = (
        MarkdownConverter(heading_style="ATX", code_language_callback=_language, strip=["img"])
        .convert_soup(main)
        .strip()
    )
    if not body:
        raise ValueError("Missing readable article body")
    return title, body


def make_link(link: ExtractedLink) -> LinkRecord:
    url = link.fetch_url or link.normalized_url
    return LinkRecord(
        url_hash=link.url_hash,
        original_url=link.original_url,
        resolved_url=url,
        domain=urlsplit(url).hostname if url else None,
        link_type=classify_url(url) if url else "other",
    )


def _successful_link(
    record: LinkRecord, title: str | None, body: str, status: int | None
) -> LinkRecord:
    return record.model_copy(
        update={
            "title": title,
            "content_markdown": body,
            "content_sha256": sha256(body.encode()).hexdigest(),
            "fetch_status": "ok",
            "http_status": status,
            "fetched_at": utc_now_iso(),
        }
    )


class LinkFetcher:
    def __init__(
        self,
        settings: Settings,
        rendered_reader: RenderedReader | None = None,
        *,
        resolver: Resolver = resolve_addresses,
        network_backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self._timeout = settings.http_timeout_seconds
        self._concurrency = settings.link_concurrency
        self._rendered_reader = rendered_reader
        self._resolver = resolver
        self._network_backend = network_backend or cast(
            httpcore.AsyncNetworkBackend, httpcore.AnyIOBackend()
        )

    async def fetch(
        self, links: list[ExtractedLink], cached: Mapping[str, LinkRecord], refresh: bool
    ) -> list[tuple[LinkRecord, bool]]:
        """Return a resolved record and whether its content was reused for each input."""
        semaphore = asyncio.Semaphore(self._concurrency)
        requests: dict[str, asyncio.Task[RequestResult]] = {}
        rendered: dict[str, str | IngestError] = {}
        browser_lock = asyncio.Lock()
        handoff: UserHandoffRequiredError | None = None
        reader = self._rendered_reader
        outcomes: list[asyncio.Task[tuple[LinkRecord, bool]]] = []
        try:
            async with (
                httpx.AsyncClient(
                    timeout=self._timeout,
                    trust_env=False,
                    transport=PublicHTTPTransport(self._resolver, self._network_backend),
                ) as client,
                asyncio.TaskGroup() as tasks,
            ):

                async def get(url: str) -> RequestResult:
                    async with semaphore:
                        return await self._request(client, url)

                async def request_once(url: str) -> RequestResult:
                    # Redirects and direct URLs share the same in-flight request.
                    if url not in requests:
                        requests[url] = tasks.create_task(get(url))
                    return await requests[url]

                async def read_once(url: str) -> str:
                    nonlocal handoff
                    # Only one navigation can use the rendered-page TaskSpace at a time.
                    async with browser_lock:
                        if handoff is not None:
                            raise handoff
                        key = normalize_url(url)
                        if key not in rendered:
                            assert reader is not None
                            try:
                                rendered[key] = await reader(url)
                            except UserHandoffRequiredError as exc:
                                handoff = exc
                                raise
                            except IngestError as exc:
                                rendered[key] = exc
                        result = rendered[key]
                        if isinstance(result, IngestError):
                            raise result
                        return result

                outcomes = [
                    tasks.create_task(
                        self._fetch_one(
                            request_once, read_once if reader else None, link, cached, refresh
                        )
                    )
                    for link in links
                ]
        except* UserHandoffRequiredError:
            # Restore the original exception for callers of the batch API.
            pass
        if handoff is not None:
            raise handoff
        return [task.result() for task in outcomes]

    async def _fetch_one(
        self,
        request: Callable[[str], Awaitable[RequestResult]],
        rendered_reader: RenderedReader | None,
        link: ExtractedLink,
        cached: Mapping[str, LinkRecord],
        refresh: bool,
    ) -> tuple[LinkRecord, bool]:
        record = make_link(link)
        url = link.fetch_url or link.normalized_url
        status: int | None = None
        message = "Invalid URL"
        visited: set[str] = set()
        while url is not None:
            digest = record.url_hash
            existing = cached.get(digest)
            if existing is not None and not refresh:
                return existing, True
            if is_x_url(record.resolved_url or url):
                status = None
                if record.link_type != "x_article" or rendered_reader is None:
                    message = "X content requires the ego-browser reader"
                    break
                try:
                    html = await rendered_reader(record.resolved_url or url)
                    title, body = extract_html_markdown(html, record.resolved_url or url)
                except UserHandoffRequiredError:
                    raise
                except IngestError as exc:
                    message = str(exc) or "Could not read the rendered X article"
                    break
                except ValueError:
                    message = "Unsupported, empty, or malformed document"
                    break
                return _successful_link(record, title, body, status), False
            visited.add(url)
            # Validate each redirect before requesting it, including the X-only boundary.
            response, status, message = await request(url)
            if response is not None and response.has_redirect_location:
                if len(visited) > _MAX_REDIRECTS:
                    message = "Redirect limit exceeded"
                    break
                try:
                    target = validate_fetch_url(urljoin(url, response.headers["location"]))
                    canonical = normalize_url(target)
                except ValueError:
                    message = "Invalid redirect destination"
                    break
                url = target
                if url in visited:
                    message = "Redirect loop"
                    break
                record = make_link(
                    ExtractedLink(
                        original_url=link.original_url,
                        normalized_url=canonical,
                        fetch_url=target,
                        url_hash=hash_url(canonical),
                    )
                )
                continue
            if response is not None and response.is_success:
                try:
                    title, body = extract_content(response)
                except ValueError:
                    message = "Unsupported, empty, or malformed document"
                else:
                    return _successful_link(record, title, body, status), False
            break
        return record.model_copy(
            update={
                "fetch_status": "error",
                "http_status": status,
                "error_message": message,
                "fetched_at": utc_now_iso(),
            }
        ), False

    async def _request(self, client: httpx.AsyncClient, url: str) -> RequestResult:
        status: int | None = None
        message = "Request failed"
        response: httpx.Response | None = None
        for attempt in range(_MAX_ATTEMPTS):
            status = None
            wait_header = None
            try:
                async with client.stream("GET", url, follow_redirects=False) as incoming:
                    status = incoming.status_code
                    wait_header = incoming.headers.get("retry-after")
                    if incoming.is_success:
                        chunks = bytearray()
                        async for chunk in incoming.aiter_bytes():
                            chunks.extend(chunk)
                            if len(chunks) > _MAX_BODY_BYTES:
                                raise ValueError("Response exceeds the content size limit")
                        response = httpx.Response(
                            status,
                            headers={"content-type": incoming.headers.get("content-type", "")},
                            content=bytes(chunks),
                            request=incoming.request,
                        )
                    else:
                        response = incoming
                message = f"HTTP {status}"
                if status != 429 and not 500 <= status < 600:
                    break
            except UnsafeDestinationError as exc:
                return None, None, str(exc)
            except (httpx.TransportError, httpx.DecodingError) as exc:
                response = None
                message = type(exc).__name__
                if isinstance(exc, (httpx.UnsupportedProtocol, httpx.DecodingError)):
                    break
            except (httpx.InvalidURL, ValueError):
                response = None
                message = "Invalid URL or response body"
                break
            if attempt + 1 < _MAX_ATTEMPTS:
                delay = _retry_delay(attempt, wait_header)
                if delay > self._timeout:
                    # Leave the link retryable in a future run instead of retrying early.
                    break
                await asyncio.sleep(delay)
        return response, status, message
