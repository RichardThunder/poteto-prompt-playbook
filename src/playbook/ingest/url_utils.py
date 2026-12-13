"""Extract, normalize, and classify links from public posts."""

import re
from ipaddress import ip_address
from typing import Literal
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from playbook.ingest.models import ExtractedLink
from playbook.storage import PostRecord, hash_url

type LinkType = Literal["github", "blog", "docs", "x_article", "other"]

_URL_PATTERN = re.compile(r"https?://[^\s<>\x22\x27]+", re.I)
_X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}


def validate_fetch_url(url: str) -> str:
    url = url.strip()
    if any(character.isspace() or ord(character) < 32 for character in url) or "\\" in url:
        raise ValueError("Malformed URL")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or "@" in parts.netloc:
        raise ValueError("Expected a public HTTP(S) URL")
    host = parts.hostname.rstrip(".").encode("idna").decode("ascii")
    try:
        address = ip_address(host)
    except ValueError:
        if (
            "." not in host
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host)
            or host.endswith((".localhost", ".local", ".internal"))
        ):
            raise ValueError("Expected a public hostname") from None
    else:
        if not address.is_global:
            raise ValueError("Expected a public address")
    authority = f"[{host}]" if ":" in host else host
    port = parts.port
    if port is not None and port != (443 if parts.scheme == "https" else 80):
        authority = f"{authority}:{port}"
    return urlunsplit((parts.scheme, authority, parts.path, parts.query, ""))


def normalize_url(url: str) -> str:
    fetch_url = validate_fetch_url(url)
    parts = urlsplit(fetch_url)
    tracking = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref_src"}
    if is_x_url(fetch_url):
        tracking.update({"s", "t"})
    query = []
    for field in parts.query.split("&"):
        key = unquote_plus(field.partition("=")[0]).lower()
        if not key.startswith("utm_") and key not in tracking:
            query.append(field)
    return urlunsplit(parts._replace(query="&".join(query)))


def is_x_url(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return any(host == site or host.endswith(f".{site}") for site in ("x.com", "twitter.com"))


def classify_url(url: str) -> LinkType:
    parts = urlsplit(url)
    host, path = parts.hostname or "", parts.path.lower()
    if host in {"github.com", "www.github.com", "gist.github.com"} or host.endswith(
        (".githubusercontent.com", ".githubassets.com")
    ):
        return "github"
    if host in _X_HOSTS and "/article/" in path:
        return "x_article"
    if (
        host.startswith(("docs.", "developer.", "documentation."))
        or host.endswith((".readthedocs.io", ".gitbook.io"))
        or re.search(r"/(?:docs?|documentation|reference)(?:/|$)", path)
    ):
        return "docs"
    if (
        host.startswith("blog.")
        or host == "medium.com"
        or host.endswith((".medium.com", ".substack.com", ".wordpress.com", ".blogspot.com"))
        or re.search(r"/(?:blog|posts?|articles?)(?:/|$)", path)
    ):
        return "blog"
    return "other"


def _entity_urls(value: object) -> list[tuple[str, str]]:
    if isinstance(value, str):
        return [(value, value)]
    if isinstance(value, list):
        return [pair for entry in value for pair in _entity_urls(entry)]
    if isinstance(value, dict):
        expanded = value.get("unwound_url") or value.get("expanded_url") or value.get("expandedUrl")
        original = value.get("url") or value.get("href") or expanded
        if isinstance(original, str):
            return [(original, expanded if isinstance(expanded, str) else original)]
    return []


def _trim_link(url: str) -> str:
    url = url.rstrip(".,!?;:")
    for left, right in (("(", ")"), ("[", "]"), ("{", "}")):
        while url.endswith(right) and url.count(right) > url.count(left):
            url = url[:-1]
    return url


def extract_links(post: PostRecord) -> list[ExtractedLink]:
    raw = post.raw_json
    pairs = _entity_urls(raw.get("links")) + _entity_urls(raw.get("urls"))
    pairs.extend(_entity_urls(raw.get("snapshot_links")))
    for key in ("entities", "extended_entities", "legacy"):
        entity = raw.get(key)
        if isinstance(entity, dict):
            nested = entity.get("entities", entity)
            if isinstance(nested, dict):
                pairs.extend(_entity_urls(nested.get("urls")))
    structured = {original for original, _ in pairs}
    pairs.extend(
        (url, url)
        for match in _URL_PATTERN.finditer(post.text)
        if (url := _trim_link(match.group())) not in structured
    )
    extracted: dict[str, ExtractedLink] = {}
    for original, target in pairs:
        try:
            fetch_url = validate_fetch_url(target)
            normalized = normalize_url(fetch_url)
        except ValueError:
            normalized = fetch_url = None
        if normalized and is_x_url(normalized) and classify_url(normalized) != "x_article":
            continue
        digest = hash_url(normalized or original)
        extracted.setdefault(
            digest,
            ExtractedLink(
                original_url=original,
                normalized_url=normalized,
                fetch_url=fetch_url,
                url_hash=digest,
            ),
        )
    return list(extracted.values())
