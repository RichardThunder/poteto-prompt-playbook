"""Versioned contracts for generated reports."""

import html
import posixpath
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, unquote, urlsplit

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from playbook.eval.models import VariantMetrics
from playbook.prompts.models import EvidenceRef

REPORT_SCHEMA_VERSION = "1.5.0"
type Scenario = Literal["cost_sensitive", "balanced", "high_accuracy"]
type InputBreakdownSource = Literal["measured", "estimated", "unavailable"]
_SENSITIVE_URL_PARAM = re.compile(
    r"(?:^|[._-])(?:access[_-]?token|refresh[_-]?token|id[_-]?token|auth[_-]?token|csrf[_-]?token|"
    r"token|api[_-]?key|access[_-]?key|private[_-]?key|secret|password|passwd|passphrase|"
    r"pwd|credential|"
    r"cookie|authorization|auth|session(?:[_-]?id)?|sess(?:[_-]?id)?|sid|sig|signature|key)$|"
    r"(?:php|j|asp|asp\.net_?)?sess(?:ion)?[_-]?id|"
    r"x-amz-(?:security-token|credential|signature)",
    re.I,
)
CREDENTIAL_TOKEN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"sk-[\w-]+|(?:sk|rk)_(?:live|test)_[\w-]+|whsec_[\w-]+|"
    r"gh[pousr]_[\w]+|github_pat_[\w]+|"
    r"gl(?:pat|ptt|rt|rtr|dt|cbt|imt|oas|oat|ft|soat|agent)-[\w-]+|"
    r"xox[baprs]-[\w-]+|xapp-\d-[\w-]+|"
    r"hf_[A-Za-z0-9]{16,}|npm_[A-Za-z0-9]{16,}|pypi-[A-Za-z0-9_-]{16,}|"
    r"SG\.[\w-]{16,}\.[\w-]{16,}|SK[0-9a-f]{32}|"
    r"do[por]_v1_[0-9a-f]{64}|dp\.(?:pt|st|sa|scim|audit)\.[\w-]+|"
    r"lin_api_[\w-]+|sbp_[0-9a-f]{40}|sb_secret_[\w-]+|gsk_[\w-]{16,}|pplx-[\w-]{16,}|"
    r"xai-[\w-]{16,}|tvly-[\w-]{16,}|"
    r"AIza[\w-]{8,}|(?:AKIA|ASIA)[A-Z0-9]{16}|eyJ[\w-]+\.[\w-]+\.[\w-]+"
    r")(?![A-Za-z0-9])"
)
_URL_TOKEN_PATTERN = CREDENTIAL_TOKEN_PATTERN
_MAX_URL_NESTING_DEPTH = 3
_WEBHOOK_SECRET_PATHS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "hooks.slack.com",
        re.compile(r"^/(?:services|triggers|workflows|actions|commands|app)/", re.I),
    ),
    (
        "hooks.slack-gov.com",
        re.compile(r"^/(?:services|triggers|workflows|actions|commands|app)/", re.I),
    ),
    ("discord.com", re.compile(r"^/api(?:/v\d+)?/webhooks/", re.I)),
    ("discordapp.com", re.compile(r"^/api(?:/v\d+)?/webhooks/", re.I)),
    ("api.telegram.org", re.compile(r"^/(?:file/)?bot[^/\s]+", re.I)),
)
_INLINE_SCHEMELESS_HOST_PREFIX = re.compile(
    r"(?<![./%-])(?<![^\W_])(?P<host>(?:[^\W_]|[.\-%\uff0e\u3002\uff61])+)(?::\d{1,5})?/"
)
_SCHEMELESS_PATH_END = re.compile(r"[\s<>\"`|,]")
_SCHEME_AUTHORITY_URL = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)
_EMBEDDED_SCHEME_URL = re.compile(r"[a-z][a-z0-9+.-]*://", re.I)
_INLINE_ANY_SCHEME_URL = re.compile(r"[a-z][a-z0-9+.-]*://(?:(?!\]\()[^\s<>\"`|])+", re.I)
_INLINE_HTTP_URL = re.compile(r"https?://(?:(?!\]\()[^\s<>\"`|])+", re.I)
_INLINE_SCHEME_REL_URL = re.compile(
    r"(?<![\w:/])//(?:(?!\]\()[^\s<>\"`/|])(?:(?!\]\()[^\s<>\"`|])*"
)


def _split_url_trailing_punctuation(candidate: str) -> tuple[str, str]:
    url = candidate
    trailing = ""
    while url:
        last = url[-1]
        if last in ".,;:!?'":
            trailing = last + trailing
            url = url[:-1]
            continue
        if last == ")" and url.count(")") > url.count("("):
            trailing = last + trailing
            url = url[:-1]
            continue
        if last == "]" and url.count("]") > url.count("["):
            trailing = last + trailing
            url = url[:-1]
            continue
        if last == "}" and url.count("}") > url.count("{"):
            trailing = last + trailing
            url = url[:-1]
            continue
        break
    return url, trailing


def _decode_url_variants(value: str, *, max_layers: int = 3) -> tuple[list[str], bool]:
    """Iteratively percent-decode a value; return (variants, exceeded_limit)."""
    variants = [value]
    current = value
    for _ in range(max_layers):
        decoded = unquote(current)
        if decoded == current:
            return variants, False
        variants.append(decoded)
        current = decoded
    return variants, unquote(current) != current


def _normalize_candidate_hosts(hostname: str) -> tuple[list[str], bool]:
    host_variants, host_exceeded = _decode_url_variants(hostname)
    if host_exceeded:
        return [], True
    hosts: list[str] = []
    seen: set[str] = set()
    for variant in host_variants:
        for candidate in (
            variant.lower().rstrip("."),
            unicodedata.normalize("NFKC", variant).lower().rstrip("."),
        ):
            if candidate and candidate not in seen:
                seen.add(candidate)
                hosts.append(candidate)
            try:
                idna_host = candidate.encode("idna").decode("ascii").lower().rstrip(".")
            except UnicodeError:
                continue
            if idna_host and idna_host not in seen:
                seen.add(idna_host)
                hosts.append(idna_host)
    return hosts, False


def _is_webhook_hostname(hostname: str) -> bool:
    if not any(ch in hostname for ch in (".", "%", "\uff0e", "\u3002", "\uff61")):
        return False
    hosts, host_exceeded = _normalize_candidate_hosts(hostname)
    if host_exceeded:
        return True
    return any(
        host == target_host or host.endswith(f".{target_host}")
        for host in hosts
        for target_host, _ in _WEBHOOK_SECRET_PATHS
    )


def _iter_schemeless_webhook_spans(text: str) -> list[tuple[int, int, str, str]]:
    if "/" not in text:
        return []
    spans: list[tuple[int, int, str, str]] = []
    for match in _INLINE_SCHEMELESS_HOST_PREFIX.finditer(text):
        if not _is_webhook_hostname(match.group("host")):
            continue
        end_match = _SCHEMELESS_PATH_END.search(text, match.end())
        raw_end = end_match.start() if end_match is not None else len(text)
        raw_span = text[match.start() : raw_end]
        candidate, trailing = _split_url_trailing_punctuation(raw_span)
        amp_idx = candidate.find("&")
        if amp_idx != -1 and "?" not in candidate[:amp_idx]:
            candidate, trailing = _split_url_trailing_punctuation(candidate[:amp_idx])
            raw_end = match.start() + len(candidate) + len(trailing)
        spans.append((match.start(), raw_end, candidate, trailing))
    return spans


def _matches_schemeless_webhook(candidate: str) -> bool:
    match = _INLINE_SCHEMELESS_HOST_PREFIX.match(candidate)
    return match is not None and _is_webhook_hostname(match.group("host"))


def _is_nested_url_candidate(candidate: str) -> bool:
    return (
        candidate.startswith("//")
        or _SCHEME_AUTHORITY_URL.match(candidate) is not None
        or _matches_schemeless_webhook(candidate)
        or any(ch in candidate for ch in ("?", ";", "#"))
    )


def _is_safe_nested_url(candidate: str, *, depth: int) -> bool:
    if depth >= _MAX_URL_NESTING_DEPTH:
        return False
    lowered = candidate.lower()
    if lowered.startswith(("http://", "https://")):
        return is_safe_public_url(candidate, _depth=depth + 1)
    if candidate.startswith("//"):
        return is_safe_public_url(f"https:{candidate}", _depth=depth + 1)
    if _matches_schemeless_webhook(candidate):
        return is_safe_public_url(f"https://{candidate}", _depth=depth + 1)
    try:
        sub = urlsplit(candidate)
    except ValueError:
        return False
    if (
        sub.username is not None
        or sub.password is not None
        or "@" in sub.netloc
        or "%" in sub.netloc
    ):
        return False
    if sub.hostname and _has_secret_webhook_path(sub.hostname, sub.path):
        return False
    return _is_safe_url_components(sub.path, sub.query, sub.fragment, depth=depth + 1)


def _has_sensitive_path_param(path: str) -> bool:
    for segment in path.split("/"):
        if ";" not in segment:
            continue
        for param in segment.split(";")[1:]:
            if "=" not in param:
                continue
            key, val = param.split("=", 1)
            if _SENSITIVE_URL_PARAM.search(key) or _SENSITIVE_URL_PARAM.search(unquote(key)):
                return True
            if _URL_TOKEN_PATTERN.search(val) or _URL_TOKEN_PATTERN.search(unquote(val)):
                return True
    return False


def _has_unsafe_embedded_url(text: str, *, depth: int) -> bool:
    if "://" in text:
        for match in _INLINE_ANY_SCHEME_URL.finditer(text):
            url, _ = _split_url_trailing_punctuation(match.group(0))
            if not _is_safe_nested_url(url, depth=depth):
                return True
    if "//" in text:
        for match in _INLINE_SCHEME_REL_URL.finditer(text):
            candidate, _ = _split_url_trailing_punctuation(match.group(0))
            if not (
                any(ch in candidate for ch in ("@", "/", "?", ";", "#"))
                or _URL_TOKEN_PATTERN.search(candidate)
            ):
                continue
            if not _is_safe_nested_url(candidate, depth=depth):
                return True
    for _, _, candidate, _ in _iter_schemeless_webhook_spans(text):
        if not _is_safe_nested_url(candidate, depth=depth):
            return True
    return False


def _is_safe_nested_value(value: str, *, depth: int) -> bool:
    if not value:
        return True
    if not any(ch.isspace() for ch in value):
        if _is_nested_url_candidate(value) and not _is_safe_nested_url(value, depth=depth):
            return False
        return not _has_unsafe_embedded_url(value, depth=depth)
    if _has_unsafe_embedded_url(value, depth=depth):
        return False
    for raw_token in value.split():
        token, _ = _split_url_trailing_punctuation(raw_token.lstrip("([{\"'<"))
        if (
            token
            and _is_nested_url_candidate(token)
            and not _is_safe_nested_url(token, depth=depth)
        ):
            return False
    if "?" in value and "=" in value:
        query_tail = value.split("?", 1)[1].split("#", 1)[0]
        for key, _ in parse_qsl(query_tail, keep_blank_values=True):
            stripped_key = key.strip()
            if _SENSITIVE_URL_PARAM.search(stripped_key) or _SENSITIVE_URL_PARAM.search(
                unquote(stripped_key)
            ):
                return False
    return True


def _is_safe_url_components(path: str, query: str, fragment: str, *, depth: int = 0) -> bool:
    path_variants, path_exceeded = _decode_url_variants(path)
    query_variants, query_exceeded = _decode_url_variants(query)
    fragment_variants, fragment_exceeded = _decode_url_variants(fragment)
    if path_exceeded or query_exceeded or fragment_exceeded:
        return False
    decoded_parts = [*path_variants, *query_variants, *fragment_variants]
    if any(_has_sensitive_path_param(part) for part in path_variants if part):
        return False
    for path_variant in path_variants:
        embedded = _EMBEDDED_SCHEME_URL.search(path_variant)
        if embedded is not None and not _is_safe_nested_url(
            path_variant[embedded.start() :], depth=depth
        ):
            return False
        if path_variant and _has_unsafe_embedded_url(path_variant, depth=depth):
            return False
    for frag_variant in fragment_variants:
        if frag_variant and not _is_safe_nested_value(frag_variant, depth=depth):
            return False
    for part in dict.fromkeys((*query_variants, *fragment_variants)):
        if not part:
            continue
        for key, param_val in parse_qsl(part, keep_blank_values=True):
            if _SENSITIVE_URL_PARAM.search(key) or _SENSITIVE_URL_PARAM.search(unquote(key)):
                return False
            val_variants, val_exceeded = _decode_url_variants(param_val)
            if val_exceeded:
                return False
            decoded_parts.extend(val_variants)
            for candidate in val_variants:
                if not _is_safe_nested_value(candidate, depth=depth):
                    return False
    return not any(_URL_TOKEN_PATTERN.search(part) for part in decoded_parts if part)


def _normalize_url_path(path: str) -> str:
    if not path:
        return "/"
    normalized = posixpath.normpath(path)
    if normalized.startswith("//"):
        normalized = "/" + normalized.lstrip("/")
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    if path.endswith("/") and not normalized.endswith("/"):
        normalized += "/"
    return normalized


def _has_secret_webhook_path(hostname: str, path: str) -> bool:
    hosts, host_exceeded = _normalize_candidate_hosts(hostname)
    if host_exceeded:
        return True
    raw_variants, exceeded = _decode_url_variants(path)
    candidates = [*raw_variants, *(_normalize_url_path(variant) for variant in raw_variants)]
    for host in hosts:
        for target_host, pattern in _WEBHOOK_SECRET_PATHS:
            if (host == target_host or host.endswith(f".{target_host}")) and (
                exceeded or any(pattern.match(candidate) is not None for candidate in candidates)
            ):
                return True
    return False


def _is_safe_public_url_once(value: str, *, _depth: int = 0) -> bool:
    if re.search(r"[\s\x00-\x1f\x7f\\]", value):
        return False
    if _URL_TOKEN_PATTERN.search(value):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or "%" in parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or _has_secret_webhook_path(parsed.hostname, parsed.path)
    ):
        return False
    return _is_safe_url_components(parsed.path, parsed.query, parsed.fragment, depth=_depth)


def is_safe_public_url(value: str, *, _depth: int = 0) -> bool:
    """Return True only for http(s) URLs free of userinfo, session/auth params, and tokens."""
    current = value
    for _ in range(4):
        if not _is_safe_public_url_once(current, _depth=_depth):
            return False
        decoded = html.unescape(current)
        if decoded == current:
            return True
        current = decoded
    return False


def _probe_markdown_destination(dest: str) -> str | None:
    if not dest or dest == "[redacted]":
        return None
    lowered = dest.lower()
    if lowered.startswith(("http://", "https://")):
        return dest
    if dest.startswith("//"):
        if any(ch in dest for ch in ("@", "/", "?", ";", "#")) or _URL_TOKEN_PATTERN.search(dest):
            return f"https:{dest}"
        return None
    if any(ch in dest for ch in ("/", "?", ";", "#")) or _URL_TOKEN_PATTERN.search(dest):
        return (
            f"https://relative.invalid{dest}"
            if dest.startswith("/")
            else f"https://relative.invalid/{dest}"
        )
    return None


def _consume_md_container_prefix(line: str) -> int:
    """Return index after leading Markdown blockquote/list container markers in linear time."""
    pos = 0
    length = len(line)
    while pos < length:
        ws = pos
        while ws < length and line[ws] in " \t":
            ws += 1
        if ws >= length:
            return ws
        ch = line[ws]
        if ch == ">":
            pos = ws + 1
            continue
        if ch in "-*+" and ws + 1 < length and line[ws + 1] in " \t":
            pos = ws + 2
            continue
        if ch.isdigit():
            dig = ws
            while dig < length and line[dig].isdigit():
                dig += 1
            if dig < length and line[dig] in ".)" and dig + 1 < length and line[dig + 1] in " \t":
                pos = dig + 2
                continue
        return ws
    return pos


def _redact_markdown_ref_definitions(text: str, is_safe_url: Callable[[str], bool]) -> str:
    """Check Markdown link reference definitions in linear time (including multiline/containers)."""
    if "]:" not in text:
        return text
    lines = text.splitlines(keepends=True)
    changed = False
    total = len(lines)
    idx = 0
    while idx < total:
        body = lines[idx].rstrip("\r\n")
        start = _consume_md_container_prefix(body)
        if start >= len(body) or body[start] != "[":
            idx += 1
            continue
        scan_idx = idx
        scan_start = start + 1
        close_line_idx: int | None = None
        close_bracket = -1
        while scan_idx < total:
            scan_body = lines[scan_idx].rstrip("\r\n")
            if scan_idx > idx:
                scan_start = _consume_md_container_prefix(scan_body)
                if scan_start >= len(scan_body):
                    scan_idx += 1
                    break
            pos = scan_start
            line_len = len(scan_body)
            nested_open = False
            bracket_pos = -1
            while pos < line_len:
                ch = scan_body[pos]
                if ch == "\\" and pos + 1 < line_len:
                    pos += 2
                    continue
                if ch == "[":
                    nested_open = True
                    break
                if ch == "]":
                    bracket_pos = pos
                    break
                pos += 1
            if nested_open:
                if scan_idx == idx:
                    scan_idx += 1
                break
            if bracket_pos != -1:
                if scan_body[bracket_pos : bracket_pos + 2] == "]:":
                    close_line_idx = scan_idx
                    close_bracket = bracket_pos
                else:
                    scan_idx += 1
                break
            scan_idx += 1
        if close_line_idx is None:
            idx = max(idx + 1, scan_idx)
            continue
        close_body = lines[close_line_idx].rstrip("\r\n")
        after = close_bracket + 2
        while after < len(close_body) and close_body[after] in " \t":
            after += 1
        target_idx: int | None = None
        dest_offset: int | None = None
        if after < len(close_body):
            target_idx, dest_offset = close_line_idx, after
        elif close_line_idx + 1 < total:
            next_body = lines[close_line_idx + 1].rstrip("\r\n")
            target_idx, dest_offset = close_line_idx + 1, _consume_md_container_prefix(next_body)
        if target_idx is None or dest_offset is None:
            idx = close_line_idx + 1
            continue
        raw_target = lines[target_idx]
        target_body = raw_target.rstrip("\r\n")
        target_eol = raw_target[len(target_body) :]
        if dest_offset < len(target_body):
            if target_body[dest_offset] == "<":
                gt = dest_offset + 1
                while gt < len(target_body):
                    if target_body[gt] == "\\" and gt + 1 < len(target_body):
                        gt += 2
                        continue
                    if target_body[gt] == ">":
                        break
                    gt += 1
                if gt < len(target_body) and target_body[gt] == ">":
                    dest = target_body[dest_offset + 1 : gt]
                    replace_end = gt + 1
                else:
                    dest = ""
                    replace_end = dest_offset
            else:
                end = dest_offset
                while end < len(target_body) and target_body[end] not in " \t":
                    end += 1
                dest = target_body[dest_offset:end]
                replace_end = end
            probe = _probe_markdown_destination(dest)
            if probe is not None and not is_safe_url(probe):
                lines[target_idx] = (
                    f"{target_body[:dest_offset]}[redacted]{target_body[replace_end:]}{target_eol}"
                )
                changed = True
        idx = close_line_idx + 1
    return "".join(lines) if changed else text


def _redact_markdown_link_destinations(text: str, is_safe_url: Callable[[str], bool]) -> str:
    """Check Markdown inline link destinations including site-relative paths and newlines."""
    if "](" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        marker = text.find("](", pos)
        if marker == -1:
            break
        start = marker + 2
        while start < length and text[start] in " \t\r\n":
            start += 1
        if start >= length:
            break
        if text[start] == "<":
            end = start + 1
            while end < length and text[end] not in ">\r\n":
                if text[end] == "\\" and end + 1 < length:
                    end += 2
                    continue
                end += 1
            if end >= length or text[end] != ">":
                pos = start + 1
                continue
            dest = text[start + 1 : end]
            replace_start, replace_end = start, end + 1
            next_pos = end + 1
        else:
            end = start
            paren_depth = 0
            while end < length and text[end] not in " \t\r\n":
                ch = text[end]
                if ch == "\\" and end + 1 < length:
                    end += 2
                    continue
                if ch == "(":
                    paren_depth += 1
                elif ch == ")":
                    if paren_depth == 0:
                        break
                    paren_depth -= 1
                end += 1
            dest = text[start:end]
            replace_start, replace_end = start, end
            next_pos = end
        probe = _probe_markdown_destination(dest)
        if probe is not None and not is_safe_url(probe):
            parts.append(text[cursor:replace_start])
            parts.append("[redacted]")
            cursor = replace_end
        pos = next_pos
    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def redact_unsafe_urls_in_text(
    text: str, *, is_safe_url: Callable[[str], bool] = is_safe_public_url
) -> str:
    """Replace any credential-bearing URL embedded in text with [redacted]."""
    if "]:" in text:
        text = _redact_markdown_ref_definitions(text, is_safe_url)
    if "](" in text:
        text = _redact_markdown_link_destinations(text, is_safe_url)
    if "://" in text:

        def _replace_http(match: re.Match[str]) -> str:
            url, trailing = _split_url_trailing_punctuation(match.group(0))
            if is_safe_url(url):
                return match.group(0)
            if "," in url:
                prefix, rest = url.split(",", 1)
                if is_safe_url(prefix) and (
                    _SCHEME_AUTHORITY_URL.match(rest) is not None
                    or rest.startswith("//")
                    or _matches_schemeless_webhook(rest)
                ):
                    return (
                        f"{prefix},"
                        f"{redact_unsafe_urls_in_text(rest, is_safe_url=is_safe_url)}{trailing}"
                    )
            return f"[redacted]{trailing}"

        text = _INLINE_HTTP_URL.sub(_replace_http, text)
    if "//" in text:

        def _replace_scheme_rel(match: re.Match[str]) -> str:
            candidate, trailing = _split_url_trailing_punctuation(match.group(0))
            if not (
                any(ch in candidate for ch in ("@", "/", "?", ";", "#"))
                or _URL_TOKEN_PATTERN.search(candidate)
            ):
                return match.group(0)
            if is_safe_url(f"https:{candidate}"):
                return match.group(0)
            return f"[redacted]{trailing}"

        text = _INLINE_SCHEME_REL_URL.sub(_replace_scheme_rel, text)
    spans = _iter_schemeless_webhook_spans(text)
    if spans:
        out: list[str] = []
        pos = 0
        for start, raw_end, candidate, trailing in spans:
            if start < pos:
                continue
            if is_safe_url(f"https://{candidate}"):
                continue
            out.append(text[pos:start])
            out.append(f"[redacted]{trailing}")
            pos = raw_end
        if out:
            out.append(text[pos:])
            text = "".join(out)
    return text


class ReportModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class FailureExcerpt(ReportModel):
    task_id: str
    category: str
    trial_index: int
    status: str
    failure_categories: list[str]
    error_message: str | None
    failed_assertions: list[str]
    tool_calls_summary: dict[str, int]
    judge_status: str | None
    judge_error: str | None
    output_excerpt: str | None


class SuccessExcerpt(ReportModel):
    task_id: str
    category: str
    trial_index: int
    turns: int
    total_tokens: int
    latency_ms: int
    tool_calls_summary: dict[str, int]
    judge_status: str | None
    intent_score: float | None
    output_excerpt: str | None


class TokenBreakdown(ReportModel):
    input_tokens: int
    input_breakdown_source: InputBreakdownSource
    system_prompt_input_tokens: int | None
    tool_schema_input_tokens: int | None
    history_input_tokens: int | None
    uncached_input_tokens: int
    cached_input_tokens: int
    cache_write_input_tokens: int
    output_tokens: int
    reasoning_output_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    cost_per_success_usd: float | None
    avg_tokens_per_trial: float
    static_prompt_estimated_tokens: int | None


class ResolvedEvidenceRef(EvidenceRef):
    url: str | None = None
    title: str | None = None

    @field_validator("url")
    @classmethod
    def safe_source_url(cls, value: str | None) -> str | None:
        if value is None or not is_safe_public_url(value):
            return None
        return value

    @field_validator("title")
    @classmethod
    def safe_source_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return redact_unsafe_urls_in_text(value)

    @field_validator("note")
    @classmethod
    def safe_source_note(cls, value: str) -> str:
        return redact_unsafe_urls_in_text(value)


class DelegationApprovalEvidence(ReportModel):
    trials: int
    trials_with_denial: int
    trials_all_calls_denied: int
    denied_calls: int
    other_completed_calls: int
    trials_with_incomplete_evidence: int


class MatchedApprovalComparison(ReportModel):
    trials: int
    passes: int
    baseline_passes: int
    pass_rate: float
    baseline_pass_rate: float
    pass_rate_delta: float
    runner_tokens: int
    baseline_runner_tokens: int
    runner_token_delta: int
    runner_token_delta_pct: float | None


class DelegationApprovalLimitation(ReportModel):
    categories: dict[str, DelegationApprovalEvidence]
    excluded_categories: list[str]
    remaining_trials: int
    remaining_passes: int


class VariantReportData(ReportModel):
    variant_id: str
    variant_sha256: str
    manifest_available: bool
    manifest_hash_matches: bool
    instructions_verified: bool
    category: str

    @model_validator(mode="before")
    @classmethod
    def _default_legacy_instructions_verified(cls, data: object) -> object:
        if (
            isinstance(data, dict)
            and "instructions_verified" not in data
            and isinstance(data.get("manifest_hash_matches"), bool)
        ):
            return {**data, "instructions_verified": data["manifest_hash_matches"]}
        return data

    version: int | None
    description: str | None
    target_dimensions: list[str]
    applied_techniques: list[str]
    evidence_refs: list[ResolvedEvidenceRef]
    metrics: VariantMetrics
    baseline_variant_id: str | None
    baseline_comparable: bool
    cross_variant_comparable: bool = False
    token_breakdown: TokenBreakdown
    failure_taxonomy: dict[str, int]
    failure_excerpts: list[FailureExcerpt]
    success_excerpts: list[SuccessExcerpt]
    tool_calls_by_name: dict[str, int]
    strengths: list[str]
    weaknesses: list[str]
    recommendations: list[str]
    delegation_approval: dict[str, DelegationApprovalEvidence] = {}
    matched_approval_comparison: MatchedApprovalComparison | None = None


class ParetoEntry(ReportModel):
    variant_id: str
    one_shot_pass_rate: float
    total_tokens: int
    estimated_cost_usd: float
    accuracy_per_1k_tokens: float
    is_pareto_optimal: bool


class AblationEffect(ReportModel):
    variant_id: str
    dimension_codes: list[str]
    target_dimensions: list[str]
    baseline_comparable: bool
    delta_pass_rate: float | None
    delta_tool_accuracy: float | None
    delta_error_rate: float | None
    delta_intent_rate: float | None
    token_savings_pct: float | None
    delta_cost_usd: float | None
    delta_accuracy_per_1k_tokens: float | None


class Recommendation(ReportModel):
    scenario: Scenario
    variant_id: str
    rationale: str
    key_metrics: dict[str, int | float]


class PlaybookTemplate(ReportModel):
    scenario: Scenario
    variant_id: str
    variant_sha256: str
    manifest_hash_matches: bool
    instructions_verified: bool
    manifest_path: str | None
    template_path: str | None
    static_prefix_path: str | None
    rendered_prompt: str | None
    omission_reason: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _default_legacy_instructions_verified(cls, data: object) -> object:
        if (
            isinstance(data, dict)
            and "instructions_verified" not in data
            and isinstance(data.get("manifest_hash_matches"), bool)
        ):
            return {**data, "instructions_verified": data["manifest_hash_matches"]}
        return data


class RunReportBundle(ReportModel):
    report_schema_version: str = REPORT_SCHEMA_VERSION
    generated_at: str
    run_id: str
    provider: str
    model: str
    judge_model: str | None
    suite_name: str
    suite_version: int | None
    suite_sha256: str | None
    metrics_schema_version: str
    status: str
    runs_per_task: int
    total_tokens: int
    runner_total_tokens: int
    judge_total_tokens: int
    estimated_cost_usd: float
    warnings: list[str]
    baseline_variant_id: str | None
    variants: list[VariantReportData]
    rankings: dict[str, list[str]]
    ablation_effects: list[AblationEffect]
    pareto_frontier: list[ParetoEntry]
    recommendations: list[Recommendation]
    recommended_playbook: PlaybookTemplate | None = None
    delegation_approval_limitation: DelegationApprovalLimitation | None = None
    recommendation_basis: Literal["full_observed_matrix", "matched_after_approval_exclusions"] = (
        "full_observed_matrix"
    )


class GeneratedReportPaths(ReportModel):
    run_dir: Path
    summary_path: Path
    metrics_json_path: Path
    variant_paths: dict[str, Path]
