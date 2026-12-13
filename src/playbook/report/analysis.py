"""Summarize persisted traces and compare evaluation variants."""

import base64
import binascii
import json
import os
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from html import unescape as html_unescape
from math import isclose
from urllib.parse import unquote

import yaml
from pydantic import ValidationError

from playbook.analyze.taxonomy import DIMENSIONS
from playbook.eval.metrics import intent_score_for_trial
from playbook.eval.models import (
    METRICS_SCHEMA_VERSION,
    InputTokenBreakdown,
    TrialUsage,
    VariantMetrics,
)
from playbook.exceptions import ReportError
from playbook.report.models import (
    CREDENTIAL_TOKEN_PATTERN,
    AblationEffect,
    FailureExcerpt,
    InputBreakdownSource,
    ParetoEntry,
    Recommendation,
    Scenario,
    SuccessExcerpt,
    VariantReportData,
    is_safe_public_url,
    redact_unsafe_urls_in_text,
)
from playbook.storage.models import TaskResultRecord

_MAX_STRUCTURED_SANITIZE_CHARS = 65_536
_MAX_SHELL_NESTING = 4
_OMITTED_EXCERPT = "[redacted: excerpt omitted due to sanitization limit]"
# These settings configure token usage or accounting and never carry credentials.
_TOKEN_CONFIG_NAMES = frozenset(
    {
        "HF_HUB_DISABLE_IMPLICIT_TOKEN",
        "PLAYBOOK_MAX_RUN_TOKENS",
        "PLAYBOOK_MAX_TOKENS_PER_TASK",
        "PLAYBOOK_MODEL_TOKEN_PRICES",
    }
)
_SECRET_NAME = re.compile(
    r"token|key|secret|password|passwd|passphrase|credential|cookie|authorization|"
    r"(?:_pwd|_auth)$",
    re.I,
)
_SECRET_KEY = (
    r"(?:[\w-]*(?:token|api[_-]?key|private[_-]?key|client[_-]?key|signing[_-]?key|"
    r"access[_-]?key|ssh[_-]?key|tls[_-]?key|secret|password|passwd|passphrase|"
    r"credential|cookie|authorization)[\w-]*|"
    r"(?:[\w-]+[_-])?(?:pwd|auth)|\.?docker(?:configjson|cfg))"
)
_SECRET_KEY_EXACT = re.compile(rf"^{_SECRET_KEY}$", re.I)
_CLI_SECRET_FLAG_EXACT = re.compile(rf"^--{_SECRET_KEY}$", re.I)
_CLI_SECRET_ASSIGNMENT_EXACT = re.compile(rf"^--{_SECRET_KEY}=", re.I)
_HEADER_SECRET_ASSIGNMENT_EXACT = re.compile(
    r"^(?:-H|--(?:proxy-)?header)=\s*(?:(?:proxy-)?authorization|cookie)\s*:", re.I
)
_CURL_BOOL_CLASS = "012346#:BGIJLMNORSZVafgijklnpqsv"
_CURL_LONG_SECRETS = r"(?:user|proxy-user|oauth2-bearer|pass|proxy-pass)"
_CURL_SECRET_FLAG_EXACT = re.compile(
    rf"^(?:-[{_CURL_BOOL_CLASS}]*[uUb]|(?i:--{_CURL_LONG_SECRETS}))$"
)
_CURL_SECRET_ASSIGNMENT_EXACT = re.compile(
    rf"^(?:-[{_CURL_BOOL_CLASS}]*[uUb].+|(?i:--{_CURL_LONG_SECRETS})=.*)$"
)
_CURL_CERT_FLAG_EXACT = re.compile(rf"^(?:-[{_CURL_BOOL_CLASS}]*E|(?i:--(?:proxy-)?cert))$")
_CURL_CERT_ASSIGNMENT_EXACT = re.compile(
    rf"^(?:-[{_CURL_BOOL_CLASS}]*E.*:.*|(?i:--(?:proxy-)?cert)=.*:.*)$"
)
_CURL_PROXY_FLAG_EXACT = re.compile(rf"^(?:-[{_CURL_BOOL_CLASS}]*x|(?i:--(?:pre)?proxy))$")
_CURL_PROXY_ASSIGNMENT_EXACT = re.compile(
    rf"^(?:-[{_CURL_BOOL_CLASS}]*x.+@.+|(?i:--(?:pre)?proxy)=.+@.+)$"
)
_PROXY_CRED_VALUE = re.compile(r"[^\s/@]*:[^\s/@]+@")
_CURL_HEADER_FLAG_EXACT = re.compile(rf"^(?:-[{_CURL_BOOL_CLASS}]*H|(?i:--(?:proxy-)?header))$")
_CURL_HEADER_ASSIGNMENT_EXACT = re.compile(
    rf"^(?:-[{_CURL_BOOL_CLASS}]*H|(?i:--(?:proxy-)?header)=)\s*(?:(?:proxy-)?authorization|cookie)\s*:",
    re.I,
)
_SHELL_EXECUTABLES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "fish"})
_LOGIN_P_EXECUTABLES = frozenset(
    {"docker", "podman", "nerdctl", "buildah", "skopeo", "oras", "helm", "crane"}
)
_MYSQL_ATTACHED_P_EXECUTABLES = frozenset(
    {
        "mysql",
        "mysqldump",
        "mysqladmin",
        "mysqlimport",
        "mysqlshow",
        "mysqlcheck",
        "mysqlpump",
        "mysqlslap",
        "mysqlbinlog",
        "mariadb",
        "mariadb-dump",
        "mariadb-admin",
        "mariadb-import",
        "mariadb-show",
        "mariadb-check",
        "mariadb-slap",
        "mariadb-binlog",
    }
)
_REDIS_AUTH_EXECUTABLES = frozenset(
    {"redis-cli", "valkey-cli", "redis-benchmark", "valkey-benchmark"}
)
_REDIS_VALUE_FLAGS = frozenset(
    {
        "-h",
        "-p",
        "-s",
        "-a",
        "--pass",
        "-u",
        "-n",
        "-r",
        "-i",
        "-d",
        "--user",
        "--cacert",
        "--cacertdir",
        "--cert",
        "--key",
        "--sni",
        "--pattern",
    }
)
_JAVA_PROP_UNICODE_ESC = re.compile(r"\\u([0-9a-fA-F]{4})")
_JAVA_PROP_SIMPLE_ESC = re.compile(r"\\(.)")
_JAVA_PROP_PROSE_WORDS = frozenset(
    {
        "is",
        "was",
        "are",
        "were",
        "be",
        "must",
        "should",
        "can",
        "will",
        "may",
        "not",
        "policy",
        "reset",
        "rotation",
        "required",
        "missing",
        "invalid",
        "expired",
        "mismatch",
        "failed",
        "error",
        "errors",
        "check",
        "checks",
        "budget",
        "usage",
        "savings",
        "count",
        "limit",
        "reduction",
        "consumption",
        "efficiency",
        "overhead",
        "ratio",
        "metric",
        "metrics",
        "rate",
        "delta",
        "header",
        "headers",
        "for",
        "of",
        "to",
        "in",
        "on",
        "with",
        "from",
        "by",
    }
)
_PGPASS_HOST_RE = re.compile(r"^(?:\*|[A-Za-z0-9._*-]+)$")
_LOGIN_GLOBAL_ARG_FLAGS = frozenset(
    {
        "-H",
        "--host",
        "-c",
        "--context",
        "-l",
        "--log-level",
        "--config",
        "--tlscacert",
        "--tlscert",
        "--tlskey",
        "--root",
        "--runroot",
        "--storage-driver",
        "--storage-opt",
        "--connection",
        "--url",
        "--identity",
        "--kubeconfig",
        "--kube-context",
        "--namespace",
        "-n",
    }
)
_LOGIN_GLOBAL_BOOL_FLAGS = frozenset(
    {
        "-D",
        "--debug",
        "--tls",
        "--tlsverify",
        "-v",
        "--version",
        "-h",
        "--help",
        "--syslog",
        "--remote",
        "-r",
        "--noout",
        "--rootless-cni",
    }
)
_STDIN_SECRET_FLAGS = frozenset(
    {
        "--password-stdin",
        "--token-stdin",
        "--secret-stdin",
        "--passphrase-stdin",
        "--with-token",
    }
)
_FALSY_BOOL_VALUES = frozenset({"false", "0", "no", "off"})
_SHELL_COMPOUND_WORDS = frozenset(
    {
        "{",
        "}",
        "if",
        "then",
        "else",
        "elif",
        "fi",
        "for",
        "while",
        "until",
        "do",
        "done",
        "case",
        "esac",
        "function",
    }
)
_NETRC_OAUTH_LOGIN_SENTINELS = frozenset({"x-oauth-basic", ""})
_XML_ATTR_KV = re.compile(
    r"""(?P<name>[\w.-]+(?::[\w.-]+)?)\s*=\s*(?:"(?P<dval>[^"]*)"|'(?P<sval>[^']*)')"""
)
_SHELL_BOOL_SHORT_FLAGS = frozenset("abBcCefhHiklmnpqrstuvxETPD")
_SHELL_BOOL_LONG_FLAGS = frozenset(
    {
        "--login",
        "--noprofile",
        "--norc",
        "--posix",
        "--restricted",
        "--verbose",
        "--noediting",
        "--debugger",
        "--dump-po-strings",
        "--dump-strings",
        "--help",
        "--version",
        "--interactive",
        "--stdin",
        "--no-config",
        "--private",
    }
)
_SHELL_ARG_FLAGS = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
_SHELL_COMMAND_KEYWORDS = frozenset(
    {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "coproc"}
)
_PROMPT_PREFIX = re.compile(r"^[+$#]+$")
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPER_BOOL_FLAGS: dict[str, frozenset[str]] = {
    "env": frozenset({"-i", "-0", "-v", "--ignore-environment", "--null", "--debug"}),
    "time": frozenset(
        {"-a", "-h", "-l", "-p", "-q", "-v", "--append", "--portability", "--quiet", "--verbose"}
    ),
    "sudo": frozenset(
        {
            "-A",
            "-b",
            "-B",
            "-E",
            "-H",
            "-i",
            "-k",
            "-K",
            "-l",
            "-n",
            "-N",
            "-P",
            "-s",
            "-S",
            "-v",
            "-V",
            "--askpass",
            "--background",
            "--bell",
            "--preserve-env",
            "--set-home",
            "--login",
            "--reset-timestamp",
            "--remove-timestamp",
            "--list",
            "--non-interactive",
            "--no-update",
            "--preserve-groups",
            "--shell",
            "--stdin",
            "--validate",
            "--version",
        }
    ),
    "timeout": frozenset({"-v", "--preserve-status", "--foreground", "--verbose"}),
    "exec": frozenset({"-c", "-l"}),
    "command": frozenset({"-p", "-v", "-V"}),
    "nohup": frozenset(),
    "nice": frozenset(),
    "stdbuf": frozenset(),
}
_WRAPPER_ARG_FLAGS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "time": frozenset({"-o", "-f", "--output", "--format"}),
    "sudo": frozenset(
        {
            "-u",
            "-g",
            "-C",
            "-D",
            "-h",
            "-p",
            "-r",
            "-R",
            "-t",
            "-T",
            "-U",
            "--user",
            "--group",
            "--chdir",
            "--chroot",
            "--host",
            "--prompt",
            "--role",
            "--type",
            "--command-timeout",
            "--other-user",
        }
    ),
    "timeout": frozenset({"-k", "-s", "--kill-after", "--signal"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "exec": frozenset({"-a"}),
}
_SHELL_WRAPPERS = frozenset(_WRAPPER_BOOL_FLAGS)
_DURATION_ARG = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
_CONTRACTION_TAIL = re.compile(r"^(?:s|t|re|ve|ll|d|m)(?=$|[\s,.;:!?])", re.I)
_DOUBLE_QUOTED_LITERAL = re.compile(r'"(?:\\.|[^"\\\r\n])*"')


class _UnsafeExcerptError(Exception):
    """Raised when an excerpt cannot be safely sanitized within depth/size bounds."""


_SINGLE_QUOTED = r"'(?:''|\\.|[^'\\])*'"
_DOUBLE_QUOTED = r'"(?:\\.|[^"\\])*"'
_ARGV_SECRET_PAIR = re.compile(
    rf"""(?P<prefix>(?:"--{_SECRET_KEY}"|'--{_SECRET_KEY}')\s*,\s*)"""
    rf"(?P<value>{_DOUBLE_QUOTED}|{_SINGLE_QUOTED})",
    re.I,
)
_ARGV_SECRET_ASSIGNMENT = re.compile(
    rf"""(?:"--{_SECRET_KEY}=(?:\\.|[^"\\])*"|'--{_SECRET_KEY}=(?:''|\\.|[^'\\])*')""",
    re.I,
)
_ARGV_HEADER_PAIR = re.compile(
    r"""(?P<prefix>(?:"(?:-H|--header)"|'(?:-H|--header)')\s*,\s*)"""
    r"""(?P<value>"\s*(?:authorization|cookie)\s*:(?:\\.|[^"\\])*"|"""
    r"""'\s*(?:authorization|cookie)\s*:(?:''|\\.|[^'\\])*')""",
    re.I,
)
_HEADER_SECRET_VALUE = re.compile(r"^\s*(?:(?:proxy-)?authorization|cookie)\s*:", re.I)
_YAML_TAGS = r"(?:[ \t]+(?:![^\s]+|&[^\s]+))*"
_FENCE_OPEN_LINE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_LINE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*$")
_ODBC_BRACED_ASSIGNMENT = re.compile(
    r"\b(?:(?:[\w-]+[_-])?pwd|[\w-]*(?:password|passwd)[\w-]*)[ \t]*=[ \t]*\{",
    re.I,
)
_SINGLE_LINE_KV = re.compile(
    rf"""(?P<prefix>\b{_SECRET_KEY}["']?[ \t]*[:=][ \t]*)"""
    rf"(?P<value>{_DOUBLE_QUOTED}|{_SINGLE_QUOTED}|[^\r\n]+)",
    re.I,
)
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [^-\r\n]+-----[\s\S]*?(?:-----END [^-\r\n]+-----|\Z)"),
    re.compile(
        r"""(?<!\S)(?:-H|--header)(?:\s*=\s*|\s+)"""
        r"""(?:"(?:authorization|cookie)\s*:(?:\\.|[^"\\])*" """
        r"""|'(?:authorization|cookie)\s*:(?:''|\\.|[^'\\])*')""",
        re.I | re.X,
    ),
    re.compile(
        rf"""(?im)^(?P<indent>[ \t]*)(?:(?P<dash>-)(?P<gap>[ \t]+))?"""
        rf"""["']?{_SECRET_KEY}["']?[ \t]*:"""
        rf"""{_YAML_TAGS}(?:[ \t]+[|>](?:[+-]?\d?|\d[+-])?)?"""
        r"""[ \t]*(?:#[^\r\n]*)?(?=\r?$)"""
        r"""(?:\r?\n(?:(?P=indent)(?(dash)[ \t](?P=gap))[ \t]+[^\r\n]*"""
        r"""|[ \t]*(?:#[^\r\n]*)?(?=\r?$)))+"""
    ),
    CREDENTIAL_TOKEN_PATTERN,
    re.compile(
        r"""\b(?:proxy-)?authorization["']?\s*[:=]\s*["']?(?:bearer|basic)\s+[^\s"'<>]+""",
        re.I,
    ),
    re.compile(r"\bbearer\s+[\w~./+=-]+", re.I),
    re.compile(r"(?<=://)[^\s/@]*:[^\s/@]+(?=@)"),
)
_STANDALONE_BASIC_AUTH = re.compile(
    r"\bbasic\s+(?P<blob>[A-Za-z0-9+/]{4,}={0,2})(?![A-Za-z0-9+/=])",
    re.I,
)
_K8S_SECRET_KIND_LINE = re.compile(
    r"(?im)^[ \t]*(?:-\s+)?kind[ \t]*:[ \t]*[\"']?secret(?:list)?[\"']?[ \t]*(?:#.*)?$"
)
_K8S_SECRET_UNREDACTED_DATA = re.compile(
    r"(?m)^[ \t]*(?:-\s+)?(?:data|stringData)[ \t]*:"
    r"(?!\s*(?:\"\[redacted\]\"|'\[redacted\]'|\[redacted\]|\{\}|null|~)(?:[ \t]*(?:#.*)?)(?:\r?$))"
)


_NETRC_PRECHECK_TABLE = str.maketrans("", "", "\\\"'")


def _scan_netrc_token(
    text: str,
    pos: int,
    *,
    allow_comments: bool,
    allow_multiline_quotes: bool,
    quotes: str,
    quote_only_at_start: bool,
    single_quote_anywhere: bool,
) -> tuple[int, int, str, bool, bool] | None:
    """Scan one .netrc token under the given quote mode: (start, end, val, line_start, unclosed)."""
    length = len(text)
    at_line_start = pos == 0 or text[pos - 1] in "\r\n"
    while pos < length:
        ch = text[pos]
        if ch in " \t":
            pos += 1
            continue
        if ch in "\r\n":
            pos += 1
            at_line_start = True
            continue
        if ch == "#" and allow_comments:
            while pos < length and text[pos] not in "\r\n":
                pos += 1
            if pos >= length:
                return None
            if text[pos] == "\r" and pos + 1 < length and text[pos + 1] == "\n":
                pos += 2
            else:
                pos += 1
            at_line_start = True
            continue
        break
    if pos >= length:
        return None
    start = pos
    chars: list[str] = []
    if quote_only_at_start and text[pos] in quotes:
        quote_char = text[pos]
        pos += 1
        closed = False
        while pos < length:
            qch = text[pos]
            if quote_char == '"' and qch == "\\" and pos + 1 < length:
                chars.append(text[pos + 1])
                pos += 2
                continue
            if qch == quote_char:
                pos += 1
                closed = True
                break
            if not allow_multiline_quotes and qch in "\r\n":
                break
            chars.append(qch)
            pos += 1
        return start, pos, "".join(chars), at_line_start, not closed
    while pos < length:
        ch = text[pos]
        if ch in " \t\r\n":
            break
        if (
            not quote_only_at_start
            and ch in quotes
            and (ch != "'" or single_quote_anywhere or pos == start)
        ):
            quote_char = ch
            pos += 1
            closed = False
            while pos < length:
                qch = text[pos]
                if quote_char == '"' and qch == "\\" and pos + 1 < length:
                    chars.append(text[pos + 1])
                    pos += 2
                    continue
                if qch == quote_char:
                    pos += 1
                    closed = True
                    break
                if not allow_multiline_quotes and qch in "\r\n":
                    break
                chars.append(qch)
                pos += 1
            if not closed:
                return start, pos, "".join(chars), at_line_start, True
            continue
        if ch == "\\" and pos + 1 < length:
            if text[pos + 1] == "\r" and pos + 2 < length and text[pos + 2] == "\n":
                chars.append("\n")
                pos += 3
                continue
            chars.append(text[pos + 1])
            pos += 2
            continue
        chars.append(ch)
        pos += 1
    return start, pos, "".join(chars), at_line_start, False


def _collect_netrc_password_spans(
    text: str, *, quotes: str, quote_only_at_start: bool
) -> list[tuple[int, int]]:
    """Collect password spans under one lexer mode (Python _netrclex or POSIX shlex)."""
    spans: list[tuple[int, int]] = []
    pos = 0
    while (
        tok := _scan_netrc_token(
            text,
            pos,
            allow_comments=True,
            allow_multiline_quotes=False,
            quotes=quotes,
            quote_only_at_start=quote_only_at_start,
            single_quote_anywhere=False,
        )
    ) is not None:
        start, end, raw_val, at_line_start, _ = tok
        word = raw_val.lstrip("(:;\"'`").lower()
        in_entry = False
        if word == "machine":
            if raw_val.lower() == "machine" or (start > 0 and text[start - 1] in " \t\r\n(:;\"'`"):
                host_tok = _scan_netrc_token(
                    text,
                    end,
                    allow_comments=False,
                    allow_multiline_quotes=True,
                    quotes=quotes,
                    quote_only_at_start=quote_only_at_start,
                    single_quote_anywhere=True,
                )
                if host_tok is None:
                    break
                if host_tok[4]:
                    raise _UnsafeExcerptError
                pos = host_tok[1]
                in_entry = True
        elif raw_val.lower() == "default":
            if at_line_start:
                pos = end
                in_entry = True
            else:
                peek = _scan_netrc_token(
                    text,
                    end,
                    allow_comments=True,
                    allow_multiline_quotes=False,
                    quotes=quotes,
                    quote_only_at_start=quote_only_at_start,
                    single_quote_anywhere=False,
                )
                if peek is not None and peek[2].lower() in (
                    "login",
                    "user",
                    "account",
                    "password",
                ):
                    pos = end
                    in_entry = True
        if not in_entry:
            pos = end
            continue
        login_spans: list[tuple[int, int]] = []
        has_oauth_login_sentinel = False
        while (
            kw_tok := _scan_netrc_token(
                text,
                pos,
                allow_comments=True,
                allow_multiline_quotes=False,
                quotes=quotes,
                quote_only_at_start=quote_only_at_start,
                single_quote_anywhere=True,
            )
        ) is not None:
            kw_start, kw_end, kw_raw, _kw_line_start, kw_unclosed = kw_tok
            if kw_unclosed:
                raise _UnsafeExcerptError
            kw = kw_raw.lower()
            if kw in ("login", "user", "account"):
                val_tok = _scan_netrc_token(
                    text,
                    kw_end,
                    allow_comments=False,
                    allow_multiline_quotes=True,
                    quotes=quotes,
                    quote_only_at_start=quote_only_at_start,
                    single_quote_anywhere=True,
                )
                if val_tok is None:
                    pos = kw_end
                    break
                if val_tok[4]:
                    raise _UnsafeExcerptError
                if kw in ("login", "user"):
                    login_spans.append((val_tok[0], val_tok[1]))
                pos = val_tok[1]
                continue
            if kw == "password":
                pw_tok = _scan_netrc_token(
                    text,
                    kw_end,
                    allow_comments=False,
                    allow_multiline_quotes=True,
                    quotes=quotes,
                    quote_only_at_start=quote_only_at_start,
                    single_quote_anywhere=True,
                )
                if pw_tok is None:
                    pos = kw_end
                    break
                if pw_tok[4]:
                    raise _UnsafeExcerptError
                spans.append((pw_tok[0], pw_tok[1]))
                if pw_tok[2].strip().lower() in _NETRC_OAUTH_LOGIN_SENTINELS:
                    has_oauth_login_sentinel = True
                pos = pw_tok[1]
                continue
            if kw == "default":
                if has_oauth_login_sentinel:
                    spans.extend(login_spans)
                login_spans = []
                has_oauth_login_sentinel = False
                pos = kw_end
                continue
            if kw == "machine":
                pos = kw_start
                break
            pos = kw_end
            break
        if has_oauth_login_sentinel:
            spans.extend(login_spans)
    return spans


def _redact_netrc_passwords(text: str) -> str:
    """Redact passwords in .netrc entries across Python _netrclex and POSIX shlex modes."""
    folded = text.lower().translate(_NETRC_PRECHECK_TABLE)
    if "password" not in folded or ("machine" not in folded and "default" not in folded):
        return text
    spans = _collect_netrc_password_spans(text, quotes='"', quote_only_at_start=True)
    if '"' in text or "'" in text:
        spans.extend(_collect_netrc_password_spans(text, quotes="\"'", quote_only_at_start=False))
    if not spans:
        return text
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    out: list[str] = []
    cursor = 0
    for start, end in merged:
        out.append(text[cursor:start])
        out.append("[redacted]")
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def _is_basic_auth_credential(blob: str) -> bool:
    if len(blob) % 4 != 0:
        return False
    try:
        decoded = base64.b64decode(blob, validate=True)
        text = decoded.decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False
    return ":" in text and all(
        unicodedata.category(ch) not in ("Cc", "Cs", "Co", "Cn") for ch in text
    )


def _redact_standalone_basic_auth(match: re.Match[str]) -> str:
    return "[redacted]" if _is_basic_auth_credential(match.group("blob")) else match.group(0)


_DIMENSION_CODES = {item.dimension: item.code for item in DIMENSIONS}


@dataclass(frozen=True)
class _ShellToken:
    start: int
    end: int
    value: str
    is_sep: bool = False
    is_redir: bool = False
    is_comment: bool = False
    quoted: bool = False
    name_quoted: bool = False


@dataclass(frozen=True)
class _ResolvedCommand:
    executable: str | None
    exec_offset: int
    wrapped_cmds: tuple[tuple[int, str], ...] = ()


def _redir_op_length(text: str, pos: int) -> int:
    """Return length of an unquoted shell redirection operator at pos, or 0."""
    three = text[pos : pos + 3]
    if three in ("<<<", "<<-", "&>>"):
        return 3
    two = text[pos : pos + 2]
    if two in (">>", ">|", ">&", "<<", "<>", "<&", "&>"):
        return 2
    if text[pos] in "<>":
        return 1
    return 0


def _strip_shell_redirections(segment: Sequence[_ShellToken]) -> list[_ShellToken]:
    """Remove shell redirection operators and their targets from a command's argument tokens."""
    args: list[_ShellToken] = []
    idx = 0
    total = len(segment)
    while idx < total:
        if segment[idx].is_redir:
            idx += 2
            continue
        args.append(segment[idx])
        idx += 1
    return args


def _find_shell_c_command_index(words: Sequence[str], start: int, *, shell_name: str) -> int | None:
    """Locate the inline command operand for sh/bash/zsh -c (failing closed on unknown flags)."""
    saw_c = False
    idx = start + 1
    total = len(words)
    while idx < total:
        word = words[idx]
        if word == "--":
            return idx + 1 if saw_c and idx + 1 < total else None
        if word in _SHELL_ARG_FLAGS:
            idx += 2
            continue
        if word in _SHELL_BOOL_LONG_FLAGS:
            idx += 1
            continue
        if word.startswith("--"):
            if "=" in word and word.split("=", 1)[0] in _SHELL_ARG_FLAGS:
                idx += 1
                continue
            raise _UnsafeExcerptError
        if len(word) >= 2 and word[0] in "-+" and word[1:].isalpha():
            chars = word[1:]
            if shell_name == "fish" and "C" in chars:
                raise _UnsafeExcerptError
            if any(ch not in _SHELL_BOOL_SHORT_FLAGS and ch not in "oO" for ch in chars):
                raise _UnsafeExcerptError
            if word[0] == "-" and "c" in chars:
                saw_c = True
            if "o" in chars or "O" in chars:
                idx += 2
                continue
            idx += 1
            continue
        if word.startswith("-") and len(word) > 1:
            raise _UnsafeExcerptError
        return idx if saw_c else None
    return None


def _login_p_args_offset(
    executable: str | None, words: Sequence[str], exec_offset: int
) -> int | None:
    """Return index after `login` subcommand when `-p` carries a password."""
    if executable not in _LOGIN_P_EXECUTABLES:
        return None
    idx = exec_offset + 1
    total = len(words)
    subcommands: list[str] = []
    expected_next: frozenset[str] = (
        frozenset({"registry"})
        if executable == "helm"
        else frozenset({"auth"})
        if executable == "crane"
        else frozenset({"login"})
    )
    while idx < total:
        word = words[idx]
        if not word:
            idx += 1
            continue
        if word == "--":
            break
        if word.startswith("-"):
            if "=" in word or word in _LOGIN_GLOBAL_BOOL_FLAGS:
                idx += 1
            elif (word in _LOGIN_GLOBAL_ARG_FLAGS and idx + 1 < total) or (
                idx + 2 < total
                and not words[idx + 1].startswith("-")
                and words[idx + 1].lower() not in expected_next
                and any(w.lower() == "login" for w in words[idx + 2 :])
            ):
                idx += 2
            else:
                idx += 1
            continue
        subcommands.append(word.lower())
        idx += 1
        if executable == "helm":
            if len(subcommands) == 1 and subcommands[0] == "registry":
                expected_next = frozenset({"login"})
                continue
            return idx if subcommands == ["registry", "login"] else None
        if executable == "crane":
            if len(subcommands) == 1 and subcommands[0] == "auth":
                expected_next = frozenset({"login"})
                continue
            return idx if subcommands == ["auth", "login"] else None
        return idx if subcommands == ["login"] else None
    return None


def _is_stdin_secret_flag(word: str, *, allow_bare_stdin: bool) -> tuple[bool, bool]:
    """Return (matches_stdin_flag, is_enabled) for stdin-credential CLI flags."""
    lower = word.lower()
    if "=" in lower:
        flag_name, raw_val = lower.split("=", 1)
        is_match = flag_name in _STDIN_SECRET_FLAGS or (allow_bare_stdin and flag_name == "--stdin")
        if not is_match:
            return False, False
        return True, raw_val.strip() not in _FALSY_BOOL_VALUES
    is_match = lower in _STDIN_SECRET_FLAGS or (allow_bare_stdin and lower == "--stdin")
    return is_match, is_match


@dataclass(frozen=True)
class _XmlTag:
    start: int
    end: int
    name: str
    is_closing: bool
    is_self_closing: bool
    attrs_start: int
    attrs_end: int


def _scan_xml_tags(text: str) -> list[_XmlTag]:
    """Scan XML start, end, and self-closing tags in a single linear quote-aware pass."""
    tags: list[_XmlTag] = []
    pos = 0
    length = len(text)
    while pos < length:
        lt = text.find("<", pos)
        if lt == -1:
            break
        if text.startswith("<!--", lt):
            end_comment = text.find("-->", lt + 4)
            if end_comment == -1:
                break
            pos = end_comment + 3
            continue
        if text.startswith("<![CDATA[", lt):
            end_cdata = text.find("]]>", lt + 9)
            if end_cdata == -1:
                break
            pos = end_cdata + 3
            continue
        if text.startswith(("<?", "<!"), lt):
            cur = lt + 2
            while cur < length:
                ch = text[cur]
                if ch in ('"', "'"):
                    qend = text.find(ch, cur + 1)
                    if qend == -1:
                        cur = length
                        break
                    cur = qend + 1
                    continue
                if ch == ">":
                    cur += 1
                    break
                cur += 1
            pos = cur
            continue
        cur = lt + 1
        is_closing = False
        if cur < length and text[cur] == "/":
            is_closing = True
            cur += 1
        name_start = cur
        if name_start >= length or not (text[name_start].isalpha() or text[name_start] == "_"):
            pos = lt + 1
            continue
        cur += 1
        while cur < length and (text[cur].isalnum() or text[cur] in "_.-:"):
            cur += 1
        name = text[name_start:cur]
        if cur < length and text[cur] not in " \t\r\n/>":
            pos = lt + 1
            continue
        attrs_start = cur
        valid = False
        while cur < length:
            ch = text[cur]
            if ch in ('"', "'"):
                qend = text.find(ch, cur + 1)
                if qend == -1:
                    break
                cur = qend + 1
                continue
            if ch == "<":
                break
            if ch == ">":
                valid = True
                break
            cur += 1
        if not valid:
            pos = lt + 1
            continue
        is_self_closing = not is_closing and cur > attrs_start and text[cur - 1] == "/"
        attrs_end = cur - 1 if is_self_closing else cur
        tags.append(
            _XmlTag(
                start=lt,
                end=cur + 1,
                name=name,
                is_closing=is_closing,
                is_self_closing=is_self_closing,
                attrs_start=attrs_start,
                attrs_end=attrs_end,
            )
        )
        pos = cur + 1
    return tags


def _is_secret_property_name(name: str) -> bool:
    """Return True if a property/key name or any dotted/slashed component identifies a secret."""
    cleaned = name.strip()
    if not cleaned:
        return False
    if _SECRET_KEY_EXACT.fullmatch(cleaned):
        return True
    return any(
        bool(part) and _SECRET_KEY_EXACT.fullmatch(part) for part in re.split(r"[./:@]+", cleaned)
    )


def _xml_attrs_have_secret_name(attrs: str) -> bool:
    return any(
        m.group("name").rsplit(":", 1)[-1].lower() in ("name", "key")
        and _is_secret_property_name(
            m.group("dval") if m.group("dval") is not None else m.group("sval")
        )
        for m in _XML_ATTR_KV.finditer(attrs)
    )


def _find_matching_xml_close(tags: Sequence[_XmlTag], open_idx: int) -> tuple[int, _XmlTag] | None:
    target = tags[open_idx].name.lower()
    depth = 1
    for idx in range(open_idx + 1, len(tags)):
        tag = tags[idx]
        if tag.name.lower() != target:
            continue
        if tag.is_closing:
            depth -= 1
            if depth == 0:
                return idx, tag
        elif not tag.is_self_closing:
            depth += 1
    return None


def _redis_auth_password_indices(words: Sequence[str], exec_offset: int) -> set[int]:
    """Return positional argument indices carrying passwords in `redis-cli AUTH` / `HELLO AUTH`."""
    indices: set[int] = set()
    idx = exec_offset + 1
    total = len(words)
    while idx < total:
        word = words[idx]
        if not word:
            idx += 1
            continue
        if word == "--":
            idx += 1
            if idx == total:
                break
            word = words[idx]
        elif word.startswith("-"):
            if "=" in word:
                idx += 1
            elif word in _REDIS_VALUE_FLAGS and idx + 1 < total:
                idx += 2
            else:
                idx += 1
            continue
        cmd = word.lower()
        if cmd == "auth":
            remaining = total - (idx + 1)
            if remaining == 1:
                indices.add(idx + 1)
            elif remaining == 2:
                indices.add(idx + 2)
            elif remaining > 2:
                indices.update(range(idx + 1, total))
        elif cmd == "hello":
            for scan in range(idx + 1, total):
                if words[scan].lower() == "auth" and scan + 2 < total:
                    indices.add(scan + 2)
                    break
        break
    return indices


def _xml_character_data(fragment: str) -> str:
    """Extract XML character data by stripping comments/PIs and unwrapping CDATA delimiters."""
    cleaned = re.sub(r"<!--[\s\S]*?-->", "", fragment)
    cleaned = re.sub(r"<\?[\s\S]*?\?>", "", cleaned)
    cleaned = cleaned.replace("<![CDATA[", "").replace("]]>", "")
    if "<" in cleaned:
        raise _UnsafeExcerptError
    return html_unescape(cleaned).strip()


def _decode_java_prop_key(raw_key: str) -> str:
    """Decode Java `.properties` key escapes (`\\uXXXX` and `\\<char>`)."""
    if "\\" not in raw_key:
        return raw_key
    step1 = _JAVA_PROP_UNICODE_ESC.sub(lambda m: chr(int(m.group(1), 16)), raw_key)
    escape_map = {"t": "\t", "n": "\n", "r": "\r", "f": "\f"}
    return _JAVA_PROP_SIMPLE_ESC.sub(lambda m: escape_map.get(m.group(1), m.group(1)), step1)


def _split_java_prop_line(line: str) -> tuple[str, str, str, str] | None:
    """Split a Java `.properties` line into (indent, raw_key, sep, value) handling escapes."""
    length = len(line)
    pos = 0
    while pos < length and line[pos] in " \t\f":
        pos += 1
    if pos >= length or line[pos] in "#!":
        return None
    indent = line[:pos]
    key_start = pos
    while pos < length:
        ch = line[pos]
        if ch == "\\" and pos + 1 < length:
            pos += 2
            continue
        if ch in " \t\f=:":
            break
        pos += 1
    raw_key = line[key_start:pos]
    if not raw_key or pos >= length:
        return None
    sep_start = pos
    while pos < length and line[pos] in " \t\f":
        pos += 1
    if pos < length and line[pos] in "=:":
        pos += 1
        while pos < length and line[pos] in " \t\f":
            pos += 1
    sep = line[sep_start:pos]
    value = line[pos:]
    if not sep or not value:
        return None
    return indent, raw_key, sep, value


def _redact_dotted_properties(text: str) -> str:
    """Redact Java `.properties` lines (whitespace or `=`/`:`, with escapes) naming secrets."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    changed = False
    idx = 0
    total = len(lines)
    while idx < total:
        raw_line = lines[idx]
        line_body = raw_line.rstrip("\r\n")
        parsed = _split_java_prop_line(line_body)
        if parsed is not None:
            indent, raw_key, sep, value = parsed
            decoded_key = _decode_java_prop_key(raw_key)
            val_stripped = value.strip()
            should_redact = False
            if val_stripped not in ("", "[redacted]") and _is_secret_property_name(decoded_key):
                has_explicit_sep = "=" in sep or ":" in sep
                if (
                    has_explicit_sep
                    or "." in decoded_key
                    or "_" in decoded_key
                    or "-" in decoded_key
                    or "\\" in raw_key
                ):
                    should_redact = True
                else:
                    val_words = val_stripped.split()
                    if len(val_words) == 1 or (
                        val_words[0].lower() not in _JAVA_PROP_PROSE_WORDS
                        and decoded_key == decoded_key.lower()
                    ):
                        should_redact = True
            if should_redact:
                end_idx = idx
                cur_body = line_body
                while end_idx + 1 < total:
                    bs_count = len(cur_body) - len(cur_body.rstrip("\\"))
                    if bs_count % 2 == 1:
                        end_idx += 1
                        cur_body = lines[end_idx].rstrip("\r\n")
                    else:
                        break
                end_eol = lines[end_idx][len(lines[end_idx].rstrip("\r\n")) :]
                out.append(f"{indent}{raw_key}{sep}[redacted]{end_eol}")
                changed = True
                idx = end_idx + 1
                continue
        out.append(raw_line)
        idx += 1
    return "".join(out) if changed else text


def _redact_pgpass_lines(text: str) -> str:
    """Redact passwords in PostgreSQL `.pgpass` lines (`host:port:db:user:password`)."""
    if text.count(":") < 4:
        return text
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    changed = False
    for raw_line in lines:
        line_body = raw_line.rstrip("\r\n")
        eol = raw_line[len(line_body) :]
        stripped = line_body.lstrip(" \t")
        if not stripped or stripped.startswith("#") or stripped.count(":") < 4:
            out.append(raw_line)
            continue
        colon_positions: list[int] = []
        pos = len(line_body) - len(stripped)
        length = len(line_body)
        while pos < length and len(colon_positions) < 4:
            ch = line_body[pos]
            if ch == "\\" and pos + 1 < length:
                pos += 2
                continue
            if ch == ":":
                colon_positions.append(pos)
            pos += 1
        if len(colon_positions) < 4:
            out.append(raw_line)
            continue
        lead_len = len(line_body) - len(stripped)
        host = line_body[lead_len : colon_positions[0]]
        port = line_body[colon_positions[0] + 1 : colon_positions[1]]
        db = line_body[colon_positions[1] + 1 : colon_positions[2]]
        user = line_body[colon_positions[2] + 1 : colon_positions[3]]
        password = line_body[colon_positions[3] + 1 :]
        valid_port = port == "*" or (port.isascii() and port.isdecimal())
        valid_host = (
            bool(host)
            and _PGPASS_HOST_RE.fullmatch(host.replace("\\:", "").replace("\\\\", "")) is not None
        )
        valid_db = bool(db) and not any(c.isspace() for c in db)
        valid_user = bool(user) and not any(c.isspace() for c in user)
        if (
            valid_host
            and valid_port
            and valid_db
            and valid_user
            and password
            and password != "[redacted]"
        ):
            out.append(f"{line_body[: colon_positions[3] + 1]}[redacted]{eol}")
            changed = True
            continue
        out.append(raw_line)
    return "".join(out) if changed else text


def _sanitize_xml_embedded(body: str, *, _depth: int) -> str:
    if _depth >= 3:
        if "<" in body or "password" in body.lower() or "secret" in body.lower():
            raise _UnsafeExcerptError
        return body
    redacted = _redact_xml_credentials(body, _depth=_depth + 1)
    redacted = _redact_yaml_credentials(redacted)
    redacted = _redact_embedded_json(redacted)
    redacted = _redact_netrc_passwords(redacted)
    redacted = _redact_pgpass_lines(redacted)
    redacted = _redact_raw_cli_secrets(redacted)
    redacted = _redact_dotted_properties(redacted)
    return _redact_odbc_braced_secrets(redacted)


def _redact_xml_comments(text: str, *, _depth: int = 0) -> str:
    """Sanitize XML comment bodies as embedded text, failing closed on unclosed comments."""
    if "<!--" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        start = text.find("<!--", pos)
        if start == -1:
            break
        body_start = start + 4
        end = text.find("-->", body_start)
        if end == -1:
            if text[body_start:].strip():
                raise _UnsafeExcerptError
            break
        body = text[body_start:end]
        redacted = _sanitize_xml_embedded(body, _depth=_depth)
        if redacted != body:
            parts.append(text[cursor:body_start])
            parts.append(redacted)
            cursor = end
        pos = end + 3
    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def _redact_xml_cdata(text: str, *, _depth: int = 0) -> str:
    """Sanitize XML CDATA sections (coalescing adjacent runs), failing closed across boundaries."""
    if "<![CDATA[" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        cdata_start = text.find("<![CDATA[", pos)
        if cdata_start == -1:
            break
        first_body_start = cdata_start + 9
        run_bodies: list[str] = []
        run_end = cdata_start
        scan = cdata_start
        while scan < length and text.startswith("<![CDATA[", scan):
            b_start = scan + 9
            b_end = text.find("]]>", b_start)
            if b_end == -1:
                if text[b_start:].strip():
                    raise _UnsafeExcerptError
                scan = length
                break
            run_bodies.append(text[b_start:b_end])
            run_end = b_end
            nxt = b_end + 3
            while nxt < length and text.startswith("<!--", nxt):
                c_end = text.find("-->", nxt + 4)
                if c_end == -1:
                    raise _UnsafeExcerptError
                nxt = c_end + 3
            if nxt < length and text.startswith("<![CDATA[", nxt):
                scan = nxt
            else:
                scan = b_end + 3
                break
        if not run_bodies:
            break
        combined = "".join(run_bodies)
        redacted = _sanitize_xml_embedded(combined, _depth=_depth)
        if redacted != combined:
            if "]]>" in redacted:
                raise _UnsafeExcerptError
            parts.append(text[cursor:first_body_start])
            parts.append(redacted)
            cursor = run_end
        pos = scan
    result = "".join([*parts, text[cursor:]]) if cursor else text
    unwrapped = result.replace("<![CDATA[", "").replace("]]>", "")
    if unwrapped != result and _sanitize_xml_embedded(unwrapped, _depth=_depth) != unwrapped:
        raise _UnsafeExcerptError
    return result


def _redact_xml_credentials(text: str, *, _depth: int = 0) -> str:
    """Redact credential-named XML elements, named property bodies, plists, CDATA, and attrs."""
    if "<" not in text and "&" not in text:
        return text
    text = _redact_xml_comments(text, _depth=_depth)
    text = _redact_xml_cdata(text, _depth=_depth)
    tags = _scan_xml_tags(text) if "<" in text else []
    spans: list[tuple[int, int, str]] = []
    for idx, tag in enumerate(tags):
        if tag.is_closing:
            continue
        local_name = tag.name.rsplit(":", 1)[-1]
        is_secret_tag = _is_secret_property_name(local_name)
        attrs = text[tag.attrs_start : tag.attrs_end]
        attr_matches = list(_XML_ATTR_KV.finditer(attrs)) if attrs else []
        has_secret_name = bool(attr_matches) and _xml_attrs_have_secret_name(attrs)
        if (is_secret_tag or has_secret_name) and not tag.is_self_closing:
            close_pair = _find_matching_xml_close(tags, idx)
            if close_pair is None:
                if text[tag.end :].strip():
                    raise _UnsafeExcerptError
            else:
                _, close_tag = close_pair
                body = text[tag.end : close_tag.start]
                if body.strip() and body.strip() != "[redacted]":
                    spans.append((tag.end, close_tag.start, "[redacted]"))
        if local_name.lower() == "key" and not tag.is_self_closing:
            key_close_pair = _find_matching_xml_close(tags, idx)
            if key_close_pair is not None:
                key_close_idx, key_close_tag = key_close_pair
                key_text = _xml_character_data(text[tag.end : key_close_tag.start])
                if _is_secret_property_name(key_text) and key_close_idx + 1 < len(tags):
                    val_idx = key_close_idx + 1
                    val_tag = tags[val_idx]
                    if not val_tag.is_closing and not val_tag.is_self_closing:
                        val_close_pair = _find_matching_xml_close(tags, val_idx)
                        if val_close_pair is None:
                            if text[val_tag.end :].strip():
                                raise _UnsafeExcerptError
                        else:
                            _, val_close_tag = val_close_pair
                            val_body = text[val_tag.end : val_close_tag.start]
                            if val_body.strip() and val_body.strip() != "[redacted]":
                                spans.append((val_tag.end, val_close_tag.start, "[redacted]"))
        for m in attr_matches:
            local_attr = m.group("name").rsplit(":", 1)[-1]
            val = m.group("dval") if m.group("dval") is not None else m.group("sval")
            if (
                _is_secret_property_name(local_attr)
                or (has_secret_name and local_attr.lower() == "value")
            ) and val.strip() not in ("", "[redacted]"):
                quote = '"' if m.group("dval") is not None else "'"
                spans.append(
                    (
                        tag.attrs_start + m.start(),
                        tag.attrs_start + m.end(),
                        f"{m.group('name')}={quote}[redacted]{quote}",
                    )
                )
    if spans:
        spans.sort(key=lambda item: (item[0], -item[1]))
        merged: list[tuple[int, int, str]] = []
        for start, end, replacement in spans:
            if merged and start < merged[-1][1]:
                if end <= merged[-1][1]:
                    continue
                merged[-1] = (merged[-1][0], end, "[redacted]")
            else:
                merged.append((start, end, replacement))
        parts: list[str] = []
        cursor = 0
        for start, end, replacement in merged:
            parts.append(text[cursor:start])
            parts.append(replacement)
            cursor = end
        parts.append(text[cursor:])
        text = "".join(parts)
    if "&" in text:
        unescaped = html_unescape(text)
        if unescaped != text and _sanitize_xml_embedded(unescaped, _depth=_depth) != unescaped:
            raise _UnsafeExcerptError
    return text


def _is_attached_wrapper_arg(flag: str, arg_flags: frozenset[str]) -> bool:
    return any(len(opt) == 2 and flag.startswith(opt) and len(flag) > 2 for opt in arg_flags)


def _resolve_command_executable(
    words: Sequence[str],
    *,
    allow_prose_prefix: bool = False,
    quoted: Sequence[bool] | None = None,
    name_quoted: Sequence[bool] | None = None,
) -> _ResolvedCommand:
    """Identify the executable, skipping prompts, keywords, env assignments, and wrappers."""
    idx = 0
    total = len(words)
    wrapped_cmds: list[tuple[int, str]] = []
    if allow_prose_prefix:
        for scan in range(total):
            word = words[scan]
            is_quoted = quoted[scan] if quoted is not None else False
            if word.startswith("-") or is_quoted:
                break
            if word.endswith(":"):
                idx = scan + 1
                break
            base_scan = word.rsplit("/", 1)[-1].lower()
            if (
                base_scan in _LOGIN_P_EXECUTABLES
                or base_scan in _MYSQL_ATTACHED_P_EXECUTABLES
                or base_scan in _REDIS_AUTH_EXECUTABLES
            ):
                idx = scan
                break
            if base_scan in (
                "curl",
                *_SHELL_EXECUTABLES,
                *_SHELL_WRAPPERS,
                *_SHELL_COMMAND_KEYWORDS,
            ):
                break
    while idx < total:
        word = words[idx]
        if not word:
            idx += 1
            continue
        is_quoted = quoted[idx] if quoted is not None else False
        is_name_quoted = name_quoted[idx] if name_quoted is not None else is_quoted
        if not is_quoted and _PROMPT_PREFIX.fullmatch(word):
            idx += 1
            continue
        if allow_prose_prefix and not is_quoted and word in _SHELL_COMMAND_KEYWORDS:
            idx += 1
            continue
        if not is_name_quoted and _ENV_ASSIGNMENT.match(word):
            idx += 1
            continue
        base = word.rsplit("/", 1)[-1].lower()
        if base in _SHELL_WRAPPERS:
            wrapper = base
            arg_flags = _WRAPPER_ARG_FLAGS.get(wrapper, frozenset())
            bool_flags = _WRAPPER_BOOL_FLAGS[wrapper]
            idx += 1
            while idx < total:
                nxt = words[idx]
                if nxt == "--":
                    idx += 1
                    break
                if wrapper == "env":
                    if nxt in ("-S", "--split-string"):
                        if idx + 1 >= total or idx + 2 < total:
                            raise _UnsafeExcerptError
                        wrapped_cmds.append((idx + 1, ""))
                        return _ResolvedCommand(None, total, tuple(wrapped_cmds))
                    if nxt.startswith("--split-string="):
                        if idx + 1 < total:
                            raise _UnsafeExcerptError
                        wrapped_cmds.append((idx, "--split-string="))
                        return _ResolvedCommand(None, total, tuple(wrapped_cmds))
                    if nxt.startswith("-S") and len(nxt) > 2:
                        if idx + 1 < total:
                            raise _UnsafeExcerptError
                        wrapped_cmds.append((idx, "-S"))
                        return _ResolvedCommand(None, total, tuple(wrapped_cmds))
                if nxt in arg_flags:
                    idx += 2
                    continue
                if nxt in bool_flags or _is_attached_wrapper_arg(nxt, arg_flags):
                    idx += 1
                    continue
                if nxt.startswith("--") and "=" in nxt and nxt.split("=", 1)[0] in arg_flags:
                    idx += 1
                    continue
                if nxt.startswith("-") and len(nxt) > 1:
                    raise _UnsafeExcerptError
                if wrapper == "timeout" and _DURATION_ARG.fullmatch(nxt):
                    idx += 1
                    break
                break
            continue
        return _ResolvedCommand(base, idx, tuple(wrapped_cmds))
    return _ResolvedCommand(None, total, tuple(wrapped_cmds))


def _scan_shell_tokens(text: str) -> list[_ShellToken]:
    """Tokenize shell words and command separators with POSIX quoting and line continuations."""
    tokens: list[_ShellToken] = []
    pos = 0
    length = len(text)
    while pos < length:
        ch = text[pos]
        if ch in " \t\r":
            pos += 1
            continue
        if ch == "#":
            line_start_pos = max(text.rfind("\n", 0, pos), text.rfind("\r", 0, pos)) + 1
            at_line_start = all(c in " \t" for c in text[line_start_pos:pos])
            prev_is_continuation = bool(tokens) and (
                (tokens[-1].is_sep and tokens[-1].value in ("|", "|&", "&&", "||"))
                or (
                    len(tokens) >= 2
                    and tokens[-1].is_sep
                    and tokens[-1].value == "\n"
                    and tokens[-2].is_sep
                    and tokens[-2].value in ("|", "|&", "&&", "||")
                )
            )
            if at_line_start and not prev_is_continuation:
                tokens.append(_ShellToken(pos, pos + 1, "#"))
                pos += 1
                continue
            comment_start = pos
            while pos < length and text[pos] != "\n":
                pos += 1
            tokens.append(_ShellToken(comment_start, pos, text[comment_start:pos], is_comment=True))
            continue
        if text[pos : pos + 2] == "\\\n":
            pos += 2
            continue
        if text[pos : pos + 3] == "\\\r\n":
            pos += 3
            continue
        if ch in "\n;()":
            tokens.append(_ShellToken(pos, pos + 1, ch, is_sep=True))
            pos += 1
            continue
        if ch == "|" or (ch == "&" and not (pos + 1 < length and text[pos + 1] == ">")):
            step = (
                2
                if pos + 1 < length
                and (text[pos + 1] == ch or (ch == "|" and text[pos + 1] == "&"))
                else 1
            )
            tokens.append(_ShellToken(pos, pos + step, text[pos : pos + step], is_sep=True))
            pos += step
            continue
        if redir_len := _redir_op_length(text, pos):
            tokens.append(
                _ShellToken(pos, pos + redir_len, text[pos : pos + redir_len], is_redir=True)
            )
            pos += redir_len
            continue
        word_start = pos
        decoded: list[str] = []
        saw_quote = False
        saw_eq = False
        saw_quote_before_eq = False
        emitted_redir = False
        while pos < length:
            ch = text[pos]
            if ch in " \t\r\n;|&()":
                break
            if ch in "<>":
                if not saw_quote and decoded and all(c.isdigit() for c in decoded):
                    redir_len = _redir_op_length(text, pos)
                    op = text[pos : pos + redir_len]
                    pos += redir_len
                    tokens.append(
                        _ShellToken(word_start, pos, "".join(decoded) + op, is_redir=True)
                    )
                    emitted_redir = True
                break
            if text[pos : pos + 2] == "\\\n":
                pos += 2
                continue
            if text[pos : pos + 3] == "\\\r\n":
                pos += 3
                continue
            if ch == '"':
                saw_quote = True
                if not saw_eq:
                    saw_quote_before_eq = True
                pos += 1
                while pos < length:
                    if text[pos : pos + 2] == "\\\n":
                        pos += 2
                    elif text[pos : pos + 3] == "\\\r\n":
                        pos += 3
                    elif text[pos] == "\\" and pos + 1 < length:
                        decoded.append(text[pos + 1])
                        pos += 2
                    elif text[pos] == '"':
                        pos += 1
                        break
                    else:
                        decoded.append(text[pos])
                        pos += 1
            elif ch == "'":
                if (
                    pos > word_start
                    and text[pos - 1].isalpha()
                    and _CONTRACTION_TAIL.match(text[pos + 1 :]) is not None
                ):
                    decoded.append("'")
                    pos += 1
                    continue
                saw_quote = True
                if not saw_eq:
                    saw_quote_before_eq = True
                pos += 1
                while pos < length:
                    if text[pos] == "'":
                        pos += 1
                        break
                    decoded.append(text[pos])
                    pos += 1
            elif ch == "\\" and pos + 1 < length:
                decoded.append(text[pos + 1])
                pos += 2
            else:
                if ch == "=":
                    saw_eq = True
                decoded.append(ch)
                pos += 1
        if not emitted_redir:
            tokens.append(
                _ShellToken(
                    word_start,
                    pos,
                    "".join(decoded),
                    quoted=saw_quote,
                    name_quoted=saw_quote_before_eq,
                )
            )
    return tokens


def _reformat_shell_token(original: str, redacted: str) -> str:
    if len(original) >= 2 and original[0] == "'" and original[-1] == "'":
        return "'" + redacted.replace("'", "'\"'\"'") + "'"
    if len(original) >= 2 and original[0] == '"' and original[-1] == '"':
        return json.dumps(redacted, ensure_ascii=False)
    return redacted


def _redact_nested_command(command: str, *, depth: int) -> str:
    if depth >= _MAX_SHELL_NESTING:
        raise _UnsafeExcerptError
    return _redact_raw_cli_secrets(command, depth=depth + 1)


def _redact_raw_cli_secrets(text: str, *, depth: int = 0) -> str:
    """Redact CLI credential flags using shell-aware command and word boundaries."""
    if "-" not in text:
        return text
    tokens = _scan_shell_tokens(text)
    spans: list[tuple[int, int, str]] = []
    segments: list[tuple[list[_ShellToken], list[_ShellToken], str | None]] = []
    seg_start = 0
    total = len(tokens)
    preceding_sep: str | None = None
    while seg_start < total:
        if tokens[seg_start].is_comment:
            comment_tok = tokens[seg_start]
            comment_body = comment_tok.value[1:]
            if "-" in comment_body:
                redacted_body = _redact_nested_command(comment_body, depth=depth)
                if redacted_body != comment_body:
                    spans.append((comment_tok.start, comment_tok.end, "#" + redacted_body))
            seg_start += 1
            continue
        if tokens[seg_start].is_sep:
            sep_val = tokens[seg_start].value
            if sep_val == "\n" and preceding_sep in ("|", "|&", "&&", "||"):
                seg_start += 1
                continue
            if preceding_sep in ("|", "|&") and sep_val in ("(", ")"):
                preceding_sep = f"{preceding_sep}{sep_val}"
            elif preceding_sep == ")" and sep_val in ("|", "|&"):
                preceding_sep = f"){sep_val}"
            else:
                preceding_sep = sep_val
            seg_start += 1
            continue
        seg_end = seg_start
        while seg_end < total and not tokens[seg_end].is_sep and not tokens[seg_end].is_comment:
            seg_end += 1
        raw_segment = tokens[seg_start:seg_end]
        stripped_segment = _strip_shell_redirections(raw_segment)
        segments.append((raw_segment, stripped_segment, preceding_sep))
        preceding_sep = None
        seg_start = seg_end

    for seg_idx, (raw_segment, segment, prev_sep) in enumerate(segments):
        if not segment:
            continue
        words = [tok.value for tok in segment]
        resolved = _resolve_command_executable(
            words,
            allow_prose_prefix=True,
            quoted=[tok.quoted for tok in segment],
            name_quoted=[tok.name_quoted for tok in segment],
        )
        for cmd_idx, prefix in resolved.wrapped_cmds:
            cmd_token = segment[cmd_idx]
            inner_raw = cmd_token.value[len(prefix) :]
            inner_redacted = _redact_nested_command(inner_raw, depth=depth)
            if inner_redacted != inner_raw:
                if prefix:
                    replacement = prefix + _reformat_shell_token(
                        text[cmd_token.start + len(prefix) : cmd_token.end], inner_redacted
                    )
                else:
                    replacement = _reformat_shell_token(
                        text[cmd_token.start : cmd_token.end], inner_redacted
                    )
                spans.append((cmd_token.start, cmd_token.end, replacement))
        executable = resolved.executable
        is_curl = executable == "curl"
        is_mysql = executable in _MYSQL_ATTACHED_P_EXECUTABLES
        is_redis = executable in _REDIS_AUTH_EXECUTABLES
        login_p_offset = _login_p_args_offset(executable, words, resolved.exec_offset)
        redis_auth_indices = (
            _redis_auth_password_indices(words, resolved.exec_offset) if is_redis else set()
        )
        consumes_secret_stdin = any(
            _is_stdin_secret_flag(
                word,
                allow_bare_stdin=login_p_offset is not None and w_idx >= login_p_offset,
            )[1]
            for w_idx, word in enumerate(words[resolved.exec_offset :], start=resolved.exec_offset)
        )
        if consumes_secret_stdin:
            next_sep = segments[seg_idx + 1][2] if seg_idx + 1 < len(segments) else None
            for r_idx, rtok in enumerate(raw_segment):
                if rtok.is_redir and rtok.value.endswith("<<<"):
                    if (
                        r_idx + 1 >= len(raw_segment)
                        or raw_segment[r_idx + 1].is_redir
                        or (r_idx + 1 == len(raw_segment) - 1 and next_sep == "(")
                    ):
                        raise _UnsafeExcerptError
                    target_tok = raw_segment[r_idx + 1]
                    spans.append((target_tok.start, target_tok.end, "[redacted]"))
                elif (
                    rtok.is_redir and (rtok.value.endswith("<<") or rtok.value.endswith("<<-"))
                ) or (
                    rtok.is_redir
                    and "<" in rtok.value
                    and (
                        r_idx + 1 >= len(raw_segment)
                        or raw_segment[r_idx + 1].is_redir
                        or raw_segment[r_idx + 1].value.startswith(("(", "<"))
                    )
                ):
                    raise _UnsafeExcerptError
            if prev_sep in ("|", "|&", "|(", "|&(", ")|", ")|&"):
                if prev_sep not in ("|", "|&") or seg_idx == 0:
                    raise _UnsafeExcerptError
                chain_start = seg_idx - 1
                while chain_start > 0:
                    stage_sep = segments[chain_start][2]
                    if stage_sep in ("|", "|&"):
                        chain_start -= 1
                        continue
                    if stage_sep in ("|(", "|&(", ")|", ")|&"):
                        raise _UnsafeExcerptError
                    break
                for stage_idx in range(chain_start, seg_idx):
                    stage_raw, stage_stripped, _ = segments[stage_idx]
                    if any(
                        t.is_redir and (t.value.endswith("<<") or t.value.endswith("<<-"))
                        for t in stage_raw
                    ):
                        raise _UnsafeExcerptError
                    if any(
                        not t.quoted and t.value in _SHELL_COMPOUND_WORDS for t in stage_stripped
                    ):
                        raise _UnsafeExcerptError
                first_raw = segments[chain_start][0]
                last_raw = segments[seg_idx - 1][0]
                if not first_raw or not last_raw:
                    raise _UnsafeExcerptError
                if chain_start == seg_idx - 1:
                    prev_raw, prev_stripped, _ = segments[chain_start]
                    prev_words = [t.value for t in prev_stripped]
                    prev_res = _resolve_command_executable(
                        prev_words,
                        allow_prose_prefix=True,
                        quoted=[t.quoted for t in prev_stripped],
                        name_quoted=[t.name_quoted for t in prev_stripped],
                    )
                    prev_has_redirs = any(t.is_redir for t in prev_raw)
                    if (
                        prev_res.executable in ("echo", "printf")
                        and not prev_has_redirs
                        and prev_res.exec_offset + 1 < len(prev_stripped)
                    ):
                        arg_idx = prev_res.exec_offset + 1
                        while arg_idx < len(prev_stripped):
                            arg_word = prev_stripped[arg_idx].value
                            if arg_word == "--":
                                arg_idx += 1
                                break
                            if prev_res.executable == "echo" and re.fullmatch(r"-[neE]+", arg_word):
                                arg_idx += 1
                                continue
                            break
                        if arg_idx < len(prev_stripped):
                            spans.append(
                                (
                                    prev_stripped[arg_idx].start,
                                    prev_stripped[-1].end,
                                    "[redacted]",
                                )
                            )
                    else:
                        spans.append((prev_raw[0].start, prev_raw[-1].end, "[redacted]"))
                else:
                    spans.append((first_raw[0].start, last_raw[-1].end, "[redacted]"))
        idx = resolved.exec_offset
        if executable in _SHELL_EXECUTABLES:
            cmd_idx = _find_shell_c_command_index(
                words, resolved.exec_offset, shell_name=executable
            )
            if cmd_idx is not None:
                cmd_token = segment[cmd_idx]
                inner_redacted = _redact_nested_command(cmd_token.value, depth=depth)
                if inner_redacted != cmd_token.value:
                    replacement = _reformat_shell_token(
                        text[cmd_token.start : cmd_token.end], inner_redacted
                    )
                    spans.append((cmd_token.start, cmd_token.end, replacement))
                idx = cmd_idx + 1
        seg_len = len(segment)
        while idx < seg_len:
            token = segment[idx]
            word = token.value
            if idx in redis_auth_indices:
                spans.append((token.start, token.end, "[redacted]"))
                idx += 1
                continue
            if _is_stdin_secret_flag(
                word, allow_bare_stdin=login_p_offset is not None and idx >= login_p_offset
            )[0]:
                idx += 1
                continue
            if (
                _CLI_SECRET_ASSIGNMENT_EXACT.match(word)
                or _HEADER_SECRET_ASSIGNMENT_EXACT.match(word)
                or (
                    (
                        (login_p_offset is not None and idx >= login_p_offset)
                        or (is_mysql and idx > resolved.exec_offset)
                    )
                    and word.startswith("-p")
                    and len(word) > 2
                )
                or (
                    is_redis
                    and idx > resolved.exec_offset
                    and (
                        (word.startswith("-a") and len(word) > 2)
                        or word.lower().startswith("--pass=")
                    )
                )
                or (
                    is_curl
                    and (
                        _CURL_SECRET_ASSIGNMENT_EXACT.match(word)
                        or _CURL_HEADER_ASSIGNMENT_EXACT.match(word)
                        or _CURL_CERT_ASSIGNMENT_EXACT.match(word)
                        or (
                            _CURL_PROXY_ASSIGNMENT_EXACT.match(word)
                            and _PROXY_CRED_VALUE.search(word) is not None
                        )
                    )
                )
            ):
                spans.append((token.start, token.end, "[redacted]"))
                idx += 1
                continue
            if (
                _CLI_SECRET_FLAG_EXACT.fullmatch(word)
                or (login_p_offset is not None and idx >= login_p_offset and word == "-p")
                or (
                    is_redis
                    and idx > resolved.exec_offset
                    and (word == "-a" or word.lower() == "--pass")
                )
                or (is_curl and _CURL_SECRET_FLAG_EXACT.fullmatch(word))
            ):
                val_idx = idx + 1
                if val_idx < seg_len and segment[val_idx].value == "=":
                    val_idx += 1
                if val_idx < seg_len:
                    spans.append((token.start, segment[val_idx].end, "[redacted]"))
                    idx = val_idx + 1
                    continue
            if is_curl and _CURL_CERT_FLAG_EXACT.fullmatch(word):
                val_idx = idx + 1
                if val_idx < seg_len and segment[val_idx].value == "=":
                    val_idx += 1
                if val_idx < seg_len and ":" in segment[val_idx].value:
                    spans.append((token.start, segment[val_idx].end, "[redacted]"))
                    idx = val_idx + 1
                    continue
            if is_curl and _CURL_PROXY_FLAG_EXACT.fullmatch(word):
                val_idx = idx + 1
                if val_idx < seg_len and segment[val_idx].value == "=":
                    val_idx += 1
                if val_idx < seg_len and _PROXY_CRED_VALUE.search(segment[val_idx].value):
                    spans.append((token.start, segment[val_idx].end, "[redacted]"))
                    idx = val_idx + 1
                    continue
            if word.lower() in ("-h", "--header", "--proxy-header") or (
                is_curl and _CURL_HEADER_FLAG_EXACT.fullmatch(word)
            ):
                val_idx = idx + 1
                if val_idx < seg_len and segment[val_idx].value == "=":
                    val_idx += 1
                if val_idx < seg_len and _HEADER_SECRET_VALUE.match(segment[val_idx].value):
                    spans.append((token.start, segment[val_idx].end, "[redacted]"))
                    idx = val_idx + 1
                    continue
            idx += 1
    if not spans:
        return text
    spans.sort(key=lambda item: (item[0], item[1]))
    merged: list[tuple[int, int, str]] = []
    for start, end, replacement in spans:
        if merged and start <= merged[-1][1]:
            prev_start, prev_end, prev_rep = merged[-1]
            merged_rep = (
                prev_rep
                if prev_start == start and prev_end == end and prev_rep == replacement
                else "[redacted]"
            )
            merged[-1] = (prev_start, max(prev_end, end), merged_rep)
        else:
            merged.append((start, end, replacement))
    parts: list[str] = []
    cursor = 0
    for start, end, replacement in merged:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _redact_argv_pair(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    value = match.group("value")
    if value in ('"[redacted]"', "'[redacted]'"):
        return match.group(0)
    return prefix + ('"[redacted]"' if value.startswith('"') else "'[redacted]'")


def _redact_argv_assignment(match: re.Match[str]) -> str:
    raw = match.group(0)
    return '"[redacted]"' if raw.startswith('"') else "'[redacted]'"


def _redact_json_string_cli_secret(match: re.Match[str], *, allow_blockquotes: bool = True) -> str:
    raw = match.group(0)
    if len(raw) < 4:
        return raw
    try:
        decoded = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(decoded, str) or len(decoded) > _MAX_STRUCTURED_SANITIZE_CHARS:
        return raw
    stripped = decoded.strip()
    if _CLI_SECRET_ASSIGNMENT_EXACT.match(stripped) or _HEADER_SECRET_ASSIGNMENT_EXACT.match(
        stripped
    ):
        return '"[redacted]"'
    redacted = _redact_fenced_blocks(
        decoded, allow_blockquotes=allow_blockquotes, decode_json_strings=False
    )
    redacted = _redact_inline_code_spans(redacted, decode_json_strings=False)
    if allow_blockquotes:
        redacted = _redact_markdown_blockquotes(redacted, decode_json_strings=False)
    redacted = _redact_yaml_credentials(redacted, allow_embedded=True, _depth=1)
    redacted = _redact_embedded_json(redacted)
    redacted = _redact_xml_credentials(redacted)
    redacted = _redact_netrc_passwords(redacted)
    redacted = _redact_pgpass_lines(redacted)
    redacted = _redact_raw_cli_secrets(redacted)
    redacted = _redact_dotted_properties(redacted)
    redacted = _redact_odbc_braced_secrets(redacted)
    if redacted == decoded:
        return raw
    return json.dumps(redacted, ensure_ascii=False)


def _redact_embedded_json(text: str) -> str:
    """Decode JSON objects/arrays embedded in diagnostic prose and apply structured redaction."""
    if "{" not in text and "[" not in text:
        return text
    decoder = json.JSONDecoder()
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        if text[pos] in "{[":
            try:
                _, end = decoder.raw_decode(text, pos)
            except RecursionError as exc:
                raise _UnsafeExcerptError from exc
            except ValueError:
                pos += 1
                continue
            snippet = text[pos:end]
            redacted = _redact_yaml_credentials(snippet, allow_embedded=False)
            if redacted != snippet:
                parts.append(text[cursor:pos])
                parts.append(redacted)
                cursor = end
            pos = end
            continue
        pos += 1
    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def _redact_cli_secrets(
    text: str, *, allow_blockquotes: bool = True, decode_json_strings: bool = True
) -> str:
    """Decode JSON string literals before scanning CLI shell words, then scan raw text."""
    text = _ARGV_SECRET_PAIR.sub(_redact_argv_pair, text)
    text = _ARGV_HEADER_PAIR.sub(_redact_argv_pair, text)
    text = _ARGV_SECRET_ASSIGNMENT.sub(_redact_argv_assignment, text)
    if decode_json_strings:
        text = _DOUBLE_QUOTED_LITERAL.sub(
            lambda m: _redact_json_string_cli_secret(m, allow_blockquotes=allow_blockquotes),
            text,
        )
    return _redact_raw_cli_secrets(text)


def _redact_odbc_braced_secrets(text: str) -> str:
    """Redact ODBC braced password values (including multiline and escaped `}}`), fail-closed."""
    if "{" not in text or "=" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        match = _ODBC_BRACED_ASSIGNMENT.search(text, pos)
        if match is None:
            break
        scan = match.end()
        closed = -1
        while scan < length:
            if text[scan] == "}":
                if scan + 1 < length and text[scan + 1] == "}":
                    scan += 2
                    continue
                closed = scan
                break
            scan += 1
        if closed == -1:
            raise _UnsafeExcerptError("unclosed braced password assignment")
        parts.append(text[cursor : match.start()])
        parts.append("[redacted]")
        cursor = closed + 1
        pos = cursor
    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def _redact_single_line_kv(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    value = match.group("value")
    if value in ('"[redacted]"', "'[redacted]'", "[redacted]"):
        return match.group(0)
    if value.startswith('"'):
        return prefix + '"[redacted]"'
    if value.startswith("'"):
        return prefix + "'[redacted]'"
    return "[redacted]"


_YAML_MAPPING_LINE = re.compile(r"""^[^:\r\n]+:(?:[ \t]|$)""")


def _redact_embedded_yaml(text: str) -> str:
    """Redact valid YAML blocks/manifests embedded after non-YAML prose lines."""
    lines = text.splitlines(keepends=True)
    if len(lines) < 2:
        return text
    out: list[str] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.lstrip(" \t")
        if not stripped or (":" not in line and "[" not in line):
            out.append(line)
            idx += 1
            continue
        indent = len(line) - len(stripped)
        single_end = idx + 1
        allow_seq = stripped.rstrip().endswith(":")
        while single_end < len(lines):
            nxt = lines[single_end]
            nxt_stripped = nxt.lstrip(" \t")
            nxt_indent = len(nxt) - len(nxt_stripped)
            if (
                not nxt_stripped.strip()
                or nxt_indent > indent
                or (allow_seq and nxt_indent == indent and nxt_stripped.startswith("- "))
            ):
                single_end += 1
            else:
                break
        while single_end > idx + 1 and not lines[single_end - 1].strip():
            single_end -= 1

        # Expand across contiguous sibling YAML mapping lines so multi-key manifests
        # (such as Kubernetes `kind: Secret` with `data`/`stringData`) keep full context.
        manifest_end = single_end
        candidate_ends: list[int] = []
        if _YAML_MAPPING_LINE.match(stripped):
            cur = idx + 1
            while cur < len(lines):
                nxt = lines[cur]
                nxt_stripped = nxt.lstrip(" \t")
                nxt_indent = len(nxt) - len(nxt_stripped)
                if not nxt_stripped.strip() or nxt_stripped.startswith("#"):
                    cur += 1
                    continue
                if nxt_indent > indent:
                    cur += 1
                    continue
                if nxt_indent == indent and (
                    _YAML_MAPPING_LINE.match(nxt_stripped)
                    or nxt_stripped.startswith(("- ", "---", "..."))
                ):
                    candidate_ends.append(cur)
                    cur += 1
                    continue
                break
            manifest_end = cur
            while manifest_end > idx + 1 and not lines[manifest_end - 1].strip():
                manifest_end -= 1
            candidate_ends.append(manifest_end)

        matched_block: tuple[int, str] | None = None
        if manifest_end > single_end:
            unique_ends = sorted(
                {e for e in candidate_ends if e > single_end},
                reverse=True,
            )[:32]
            for try_end in unique_ends:
                while try_end > idx + 1 and not lines[try_end - 1].strip():
                    try_end -= 1
                block = "".join(lines[idx:try_end])
                try:
                    list(yaml.compose_all(block, Loader=yaml.SafeLoader))
                except RecursionError as exc:
                    raise _UnsafeExcerptError from exc
                except yaml.YAMLError:
                    continue
                redacted_block = _redact_yaml_credentials(block, allow_embedded=False)
                matched_block = (try_end, redacted_block)
                break

        if matched_block is not None:
            end_idx, redacted_block = matched_block
            out.append(redacted_block)
            idx = end_idx
            continue

        block = "".join(lines[idx:single_end])
        redacted_block = _redact_yaml_credentials(block, allow_embedded=False)
        if redacted_block != block:
            out.append(redacted_block)
            idx = single_end
            continue
        out.append(line)
        idx += 1
    result = "".join(out)
    if _K8S_SECRET_KIND_LINE.search(result) and _K8S_SECRET_UNREDACTED_DATA.search(result):
        raise _UnsafeExcerptError
    return result


def _mapping_has_k8s_kind(
    node: yaml.MappingNode,
    target_kinds: frozenset[str],
    seen: set[int] | None = None,
) -> bool:
    """Return True if a YAML mapping declares or merges any of `target_kinds`."""
    if seen is None:
        seen = set()
    if id(node) in seen:
        return False
    seen.add(id(node))
    has_explicit_kind = False
    for key_node, val_node in node.value:
        if not (isinstance(key_node, yaml.ScalarNode) and isinstance(key_node.value, str)):
            continue
        if key_node.value.strip().lower() == "kind":
            has_explicit_kind = True
            if isinstance(val_node, yaml.ScalarNode) and isinstance(val_node.value, str):
                if val_node.value.strip().lower() in target_kinds:
                    return True
            else:
                return True
    if has_explicit_kind:
        return False
    for key_node, val_node in node.value:
        if isinstance(key_node, yaml.ScalarNode) and key_node.value == "<<":
            if isinstance(val_node, yaml.MappingNode):
                if _mapping_has_k8s_kind(val_node, target_kinds, seen):
                    return True
            elif isinstance(val_node, yaml.SequenceNode):
                if any(
                    isinstance(item, yaml.MappingNode)
                    and _mapping_has_k8s_kind(item, target_kinds, seen)
                    for item in val_node.value
                ):
                    return True
            else:
                return True
    return False


def _mapping_has_secret_field(
    node: yaml.MappingNode,
    field: str,
    seen: set[int] | None = None,
) -> bool:
    """Return True if a YAML/JSON mapping declares or merges a secret-shaped `field`."""
    if seen is None:
        seen = set()
    if id(node) in seen:
        return False
    seen.add(id(node))
    has_explicit = False
    for key_node, val_node in node.value:
        if not (isinstance(key_node, yaml.ScalarNode) and isinstance(key_node.value, str)):
            continue
        if key_node.value.strip().lower() == field:
            has_explicit = True
            if (
                isinstance(val_node, yaml.ScalarNode)
                and isinstance(val_node.value, str)
                and _is_secret_property_name(val_node.value)
            ):
                return True
    if has_explicit:
        return False
    for key_node, val_node in node.value:
        if isinstance(key_node, yaml.ScalarNode) and key_node.value == "<<":
            if isinstance(val_node, yaml.MappingNode):
                if _mapping_has_secret_field(val_node, field, seen):
                    return True
            elif isinstance(val_node, yaml.SequenceNode) and any(
                isinstance(item, yaml.MappingNode) and _mapping_has_secret_field(item, field, seen)
                for item in val_node.value
            ):
                return True
    return False


def _mapping_has_secret_entry_name(node: yaml.MappingNode) -> bool:
    """Return True if a YAML/JSON mapping's effective `name` or `key` identifies a credential."""
    return _mapping_has_secret_field(node, "name") or _mapping_has_secret_field(node, "key")


def _is_walkable_yaml_root(doc: yaml.Node | None) -> bool:
    return isinstance(doc, (yaml.MappingNode, yaml.SequenceNode)) or (
        isinstance(doc, yaml.ScalarNode)
        and doc.style in ('"', "'", "|", ">")
        and isinstance(doc.value, str)
    )


def _redact_yaml_credentials(text: str, *, allow_embedded: bool = True, _depth: int = 0) -> str:
    """Redact values of credential-shaped keys or argv flags in valid YAML/JSON documents."""
    if (
        ":" not in text
        and "-" not in text
        and "[" not in text
        and '"' not in text
        and "'" not in text
        and "|" not in text
        and ">" not in text
        and "\\u" not in text
    ) or len(text) > _MAX_STRUCTURED_SANITIZE_CHARS:
        return text
    try:
        docs = list(yaml.compose_all(text, Loader=yaml.SafeLoader))
    except RecursionError as exc:
        raise _UnsafeExcerptError from exc
    except yaml.YAMLError:
        return _redact_embedded_yaml(text) if allow_embedded else text
    if not any(_is_walkable_yaml_root(doc) for doc in docs):
        return _redact_embedded_yaml(text) if allow_embedded else text
    spans: list[tuple[int, int, str]] = []
    visited: set[tuple[int, bool, bool, bool]] = set()

    def _add_node_span(node: yaml.Node, replacement: str) -> tuple[int, int]:
        start, end = node.start_mark.index, node.end_mark.index
        while end > start and text[end - 1] in "\r\n":
            end -= 1
        if end > start:
            spans.append((start, end, replacement))
        return start, end

    def _redact_external_anchors(
        node: yaml.Node, outer_start: int, outer_end: int, seen: set[int]
    ) -> None:
        if id(node) in seen:
            return
        seen.add(id(node))
        n_start, n_end = node.start_mark.index, node.end_mark.index
        if n_start < outer_start or n_end > outer_end:
            _add_node_span(node, '"[redacted]"')
        if isinstance(node, yaml.MappingNode):
            for k_node, v_node in node.value:
                _redact_external_anchors(k_node, outer_start, outer_end, seen)
                _redact_external_anchors(v_node, outer_start, outer_end, seen)
        elif isinstance(node, yaml.SequenceNode):
            for item in node.value:
                _redact_external_anchors(item, outer_start, outer_end, seen)

    def record_span(val_node: yaml.Node, replacement: str = '"[redacted]"') -> None:
        start, end = _add_node_span(val_node, replacement)
        _redact_external_anchors(val_node, start, end, set())

    def walk(
        node: yaml.Node | None,
        *,
        inherited_k8s_secret: bool = False,
        inherited_k8s_secret_list: bool = False,
        inherited_secret_entry_name: bool = False,
    ) -> None:
        state = (
            id(node),
            inherited_k8s_secret,
            inherited_k8s_secret_list,
            inherited_secret_entry_name,
        )
        if node is None or state in visited:
            return
        visited.add(state)
        if isinstance(node, yaml.MappingNode):
            is_k8s_secret = inherited_k8s_secret or _mapping_has_k8s_kind(
                node, frozenset({"secret"})
            )
            is_k8s_secret_list = inherited_k8s_secret_list or _mapping_has_k8s_kind(
                node, frozenset({"secretlist"})
            )
            is_secret_entry = inherited_secret_entry_name or _mapping_has_secret_entry_name(node)
            for key_node, val_node in node.value:
                if isinstance(key_node, yaml.ScalarNode) and isinstance(key_node.value, str):
                    key_str = key_node.value.strip()
                    if (
                        _is_secret_property_name(key_str)
                        or (is_k8s_secret and key_str in ("data", "stringData"))
                        or (is_secret_entry and key_str.lower() == "value")
                    ):
                        record_span(val_node)
                        continue
                    if (
                        is_k8s_secret_list
                        and key_str == "items"
                        and isinstance(val_node, yaml.SequenceNode)
                    ):
                        for item in val_node.value:
                            walk(item, inherited_k8s_secret=True)
                        continue
                    if (is_k8s_secret or is_k8s_secret_list or is_secret_entry) and key_str == "<<":
                        if isinstance(val_node, yaml.MappingNode):
                            walk(
                                val_node,
                                inherited_k8s_secret=is_k8s_secret,
                                inherited_k8s_secret_list=is_k8s_secret_list,
                                inherited_secret_entry_name=is_secret_entry,
                            )
                            continue
                        if isinstance(val_node, yaml.SequenceNode):
                            for item in val_node.value:
                                walk(
                                    item,
                                    inherited_k8s_secret=is_k8s_secret,
                                    inherited_k8s_secret_list=is_k8s_secret_list,
                                    inherited_secret_entry_name=is_secret_entry,
                                )
                            continue
                walk(val_node)
        elif isinstance(node, yaml.SequenceNode):
            items = node.value
            scalar_words = [
                item.value.strip()
                if isinstance(item, yaml.ScalarNode) and isinstance(item.value, str)
                else ""
                for item in items
            ]
            resolved = _resolve_command_executable(scalar_words)
            for cmd_idx, prefix in resolved.wrapped_cmds:
                inner_raw = scalar_words[cmd_idx][len(prefix) :]
                inner_redacted = _redact_nested_command(inner_raw, depth=0)
                if inner_redacted != inner_raw:
                    record_span(
                        items[cmd_idx],
                        json.dumps(prefix + inner_redacted, ensure_ascii=False),
                    )
            executable = resolved.executable
            exec_offset = resolved.exec_offset
            is_curl = executable == "curl"
            is_mysql = executable in _MYSQL_ATTACHED_P_EXECUTABLES
            is_redis = executable in _REDIS_AUTH_EXECUTABLES
            login_p_offset = _login_p_args_offset(executable, scalar_words, exec_offset)
            redis_auth_indices = (
                _redis_auth_password_indices(scalar_words, exec_offset) if is_redis else set()
            )
            shell_cmd_idx: int | None = None
            if executable in _SHELL_EXECUTABLES:
                cmd_idx = _find_shell_c_command_index(
                    scalar_words, exec_offset, shell_name=executable
                )
                if (
                    cmd_idx is not None
                    and isinstance(items[cmd_idx], yaml.ScalarNode)
                    and isinstance(items[cmd_idx].value, str)
                ):
                    shell_cmd_idx = cmd_idx
                    inner_raw = items[cmd_idx].value
                    inner_redacted = _redact_nested_command(inner_raw, depth=0)
                    if inner_redacted != inner_raw:
                        record_span(
                            items[cmd_idx],
                            json.dumps(inner_redacted, ensure_ascii=False),
                        )
            idx = 0
            while idx < len(items):
                if idx == shell_cmd_idx:
                    idx += 1
                    continue
                item = items[idx]
                if isinstance(item, yaml.ScalarNode) and isinstance(item.value, str):
                    flag = item.value.strip()
                    after_exec = idx >= exec_offset
                    if idx in redis_auth_indices:
                        record_span(item)
                        idx += 1
                        continue
                    if _is_stdin_secret_flag(
                        flag,
                        allow_bare_stdin=login_p_offset is not None and idx >= login_p_offset,
                    )[0]:
                        idx += 1
                        continue
                    if (
                        _CLI_SECRET_ASSIGNMENT_EXACT.match(flag)
                        or _HEADER_SECRET_ASSIGNMENT_EXACT.match(flag)
                        or (
                            (
                                (login_p_offset is not None and idx >= login_p_offset)
                                or (is_mysql and idx > exec_offset)
                            )
                            and flag.startswith("-p")
                            and len(flag) > 2
                        )
                        or (
                            is_redis
                            and idx > exec_offset
                            and (
                                (flag.startswith("-a") and len(flag) > 2)
                                or flag.lower().startswith("--pass=")
                            )
                        )
                        or (
                            is_curl
                            and after_exec
                            and (
                                _CURL_SECRET_ASSIGNMENT_EXACT.match(flag)
                                or _CURL_HEADER_ASSIGNMENT_EXACT.match(flag)
                                or _CURL_CERT_ASSIGNMENT_EXACT.match(flag)
                                or (
                                    _CURL_PROXY_ASSIGNMENT_EXACT.match(flag)
                                    and _PROXY_CRED_VALUE.search(flag) is not None
                                )
                            )
                        )
                    ):
                        record_span(item)
                        idx += 1
                        continue
                    if (
                        _CLI_SECRET_FLAG_EXACT.fullmatch(flag)
                        or (login_p_offset is not None and idx >= login_p_offset and flag == "-p")
                        or (
                            is_redis
                            and idx > exec_offset
                            and (flag == "-a" or flag.lower() == "--pass")
                        )
                        or (is_curl and after_exec and _CURL_SECRET_FLAG_EXACT.fullmatch(flag))
                    ) and idx + 1 < len(items):
                        record_span(items[idx + 1])
                        idx += 2
                        continue
                    if (
                        is_curl
                        and after_exec
                        and _CURL_CERT_FLAG_EXACT.fullmatch(flag)
                        and idx + 1 < len(items)
                        and isinstance(items[idx + 1], yaml.ScalarNode)
                        and isinstance(items[idx + 1].value, str)
                        and ":" in items[idx + 1].value
                    ):
                        record_span(items[idx + 1])
                        idx += 2
                        continue
                    if (
                        is_curl
                        and after_exec
                        and _CURL_PROXY_FLAG_EXACT.fullmatch(flag)
                        and idx + 1 < len(items)
                        and isinstance(items[idx + 1], yaml.ScalarNode)
                        and isinstance(items[idx + 1].value, str)
                        and _PROXY_CRED_VALUE.search(items[idx + 1].value)
                    ):
                        record_span(items[idx + 1])
                        idx += 2
                        continue
                    if (
                        (
                            flag.lower() in ("-h", "--header", "--proxy-header")
                            or (is_curl and after_exec and _CURL_HEADER_FLAG_EXACT.fullmatch(flag))
                        )
                        and idx + 1 < len(items)
                        and isinstance(items[idx + 1], yaml.ScalarNode)
                        and isinstance(items[idx + 1].value, str)
                        and _HEADER_SECRET_VALUE.match(items[idx + 1].value)
                    ):
                        record_span(items[idx + 1])
                        idx += 2
                        continue
                walk(item)
                idx += 1
        elif isinstance(node, yaml.ScalarNode) and isinstance(node.value, str):
            scalar_val = node.value
            working = scalar_val
            if (
                ":" in working
                and ("\n" in working or "\r" in working or "{" in working or "[" in working)
            ) or working.lstrip().startswith(("[", '"', "'")):
                if _depth >= 3:
                    lower_scalar = working.lower()
                    if "secret" in lower_scalar or "password" in lower_scalar:
                        raise _UnsafeExcerptError
                else:
                    working = _redact_yaml_credentials(
                        working, allow_embedded=True, _depth=_depth + 1
                    )
            working = _redact_xml_credentials(working)
            working = _redact_netrc_passwords(working)
            working = _redact_pgpass_lines(working)
            working = _redact_dotted_properties(working)
            if "-" in working:
                working = _redact_raw_cli_secrets(working)
            if working != scalar_val:
                record_span(node, json.dumps(working, ensure_ascii=False))

    for doc in docs:
        if _is_walkable_yaml_root(doc):
            walk(doc)
    if spans:
        spans.sort(key=lambda item: (item[0], item[1]))
        merged: list[tuple[int, int, str]] = []
        for start, end, replacement in spans:
            if merged and start <= merged[-1][1]:
                prev_start, prev_end, prev_rep = merged[-1]
                merged_rep = (
                    prev_rep
                    if prev_rep == replacement and prev_start == start and prev_end == end
                    else '"[redacted]"'
                )
                merged[-1] = (prev_start, max(prev_end, end), merged_rep)
            else:
                merged.append((start, end, replacement))
        for start, end, replacement in reversed(merged):
            text = text[:start] + replacement + text[end:]
    if (
        allow_embedded
        and _K8S_SECRET_KIND_LINE.search(text)
        and _K8S_SECRET_UNREDACTED_DATA.search(text)
    ):
        raise _UnsafeExcerptError
    return text


def _find_closing_fence_line(
    text: str, start: int, char: str, min_len: int
) -> tuple[int, int] | None:
    length = len(text)
    pos = start
    while pos < length:
        line_end = text.find("\n", pos)
        if line_end == -1:
            line_end = length
        line = text[pos:line_end].rstrip("\r")
        close_match = _FENCE_CLOSE_LINE.fullmatch(line)
        if close_match is not None:
            marker = close_match.group(1)
            if marker[0] == char and len(marker) >= min_len:
                return pos, line_end
        pos = line_end + 1 if line_end < length else length
    return None


def _redact_fenced_blocks(
    text: str, *, allow_blockquotes: bool = True, decode_json_strings: bool = True
) -> str:
    """Sanitize CommonMark fenced code blocks (backticks or tildes of length >= 3)."""
    if "```" not in text and "~~~" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        line_end = text.find("\n", pos)
        if line_end == -1:
            line_end = length
        line = text[pos:line_end].rstrip("\r")
        open_match = _FENCE_OPEN_LINE.fullmatch(line)
        if open_match is not None:
            marker, rest = open_match.group(1), open_match.group(2)
            if not (marker[0] == "`" and "`" in rest):
                body_start = line_end + 1 if line_end < length else length
                closing = _find_closing_fence_line(text, body_start, marker[0], len(marker))
                if closing is not None:
                    close_start, close_end = closing
                    inner = text[body_start:close_start]
                    redacted = _redact_inline_code_spans(
                        inner, skip_fences=False, decode_json_strings=decode_json_strings
                    )
                    if allow_blockquotes:
                        redacted = _redact_markdown_blockquotes(
                            redacted, decode_json_strings=decode_json_strings
                        )
                    redacted = _redact_yaml_credentials(redacted)
                    redacted = _redact_embedded_json(redacted)
                    redacted = _redact_xml_credentials(redacted)
                    redacted = _redact_cli_secrets(
                        redacted,
                        allow_blockquotes=allow_blockquotes,
                        decode_json_strings=decode_json_strings,
                    )
                    redacted = _redact_odbc_braced_secrets(redacted)
                    redacted = _redact_dotted_properties(redacted)
                    redacted = _redact_pgpass_lines(redacted)
                    redacted = _redact_netrc_passwords(redacted)
                    if redacted != inner:
                        parts.append(text[cursor:body_start])
                        parts.append(redacted)
                        cursor = close_start
                    pos = close_end + 1 if close_end < length else length
                    continue
        pos = line_end + 1 if line_end < length else length
    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


_BLOCKQUOTE_PREFIX = re.compile(r"^(?:[ \t]{0,3}>[ \t]?)+")


def _redact_markdown_blockquotes(text: str, *, decode_json_strings: bool = True) -> str:
    """Sanitize Markdown blockquote bodies before restoring their `>` prefixes."""
    if ">" not in text:
        return text
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    changed = False
    idx = 0
    total = len(lines)
    while idx < total:
        if _BLOCKQUOTE_PREFIX.match(lines[idx]) is None:
            out.append(lines[idx])
            idx += 1
            continue
        prefixes: list[str] = []
        bodies: list[str] = []
        raw_block: list[str] = []
        while idx < total:
            line = lines[idx]
            line_match = _BLOCKQUOTE_PREFIX.match(line)
            if line_match is not None:
                prefixes.append(line_match.group(0))
                bodies.append(line[line_match.end() :])
                raw_block.append(line)
                idx += 1
                continue
            if not line.strip():
                break
            prefixes.append("")
            bodies.append(line)
            raw_block.append(line)
            idx += 1
        body = "".join(bodies)
        redacted = _redact_fenced_blocks(
            body, allow_blockquotes=False, decode_json_strings=decode_json_strings
        )
        redacted = _redact_inline_code_spans(redacted, decode_json_strings=decode_json_strings)
        redacted = _redact_yaml_credentials(redacted)
        redacted = _redact_embedded_json(redacted)
        redacted = _redact_xml_credentials(redacted)
        redacted = _redact_cli_secrets(
            redacted, allow_blockquotes=False, decode_json_strings=decode_json_strings
        )
        redacted = _redact_odbc_braced_secrets(redacted)
        redacted = _redact_dotted_properties(redacted)
        redacted = _redact_pgpass_lines(redacted)
        redacted = _redact_netrc_passwords(redacted)
        if redacted == body:
            out.extend(raw_block)
            continue
        changed = True
        redacted_lines = redacted.splitlines(keepends=True)
        if len(redacted_lines) == len(prefixes):
            out.extend(
                prefix + rline for prefix, rline in zip(prefixes, redacted_lines, strict=True)
            )
        else:
            lead = prefixes[0]
            out.extend(lead + rline for rline in redacted_lines)
    return "".join(out) if changed else text


def _sanitize_code_span_body(inner: str, *, decode_json_strings: bool = True) -> str:
    redacted = _redact_yaml_credentials(inner)
    redacted = _redact_embedded_json(redacted)
    redacted = _redact_xml_credentials(redacted)
    redacted = _redact_cli_secrets(
        redacted, allow_blockquotes=False, decode_json_strings=decode_json_strings
    )
    redacted = _redact_odbc_braced_secrets(redacted)
    redacted = _redact_dotted_properties(redacted)
    redacted = _redact_pgpass_lines(redacted)
    redacted = _redact_netrc_passwords(redacted)
    if "\n" in redacted or "\r" in redacted:
        folded = re.sub(r"\r\n|\r|\n", " ", redacted)
        folded_redacted = _redact_cli_secrets(
            folded, allow_blockquotes=False, decode_json_strings=decode_json_strings
        )
        folded_redacted = _redact_netrc_passwords(folded_redacted)
        if folded_redacted != folded:
            return folded_redacted
    return redacted


def _redact_inline_code_spans(
    text: str, *, skip_fences: bool = True, decode_json_strings: bool = True
) -> str:
    """Sanitize CommonMark inline code spans (any backtick count, including single newlines)."""
    if "`" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    while pos < length:
        if skip_fences and (pos == 0 or text[pos - 1] == "\n"):
            line_end = text.find("\n", pos)
            if line_end == -1:
                line_end = length
            line = text[pos:line_end].rstrip("\r")
            open_match = _FENCE_OPEN_LINE.fullmatch(line)
            if open_match is not None:
                marker, rest = open_match.group(1), open_match.group(2)
                if not (marker[0] == "`" and "`" in rest):
                    body_start = line_end + 1 if line_end < length else length
                    closing = _find_closing_fence_line(text, body_start, marker[0], len(marker))
                    if closing is not None:
                        _, close_end = closing
                        pos = close_end + 1 if close_end < length else length
                        continue
        if text[pos] != "`":
            pos += 1
            continue
        run_end = pos
        while run_end < length and text[run_end] == "`":
            run_end += 1
        tick_len = run_end - pos
        search = run_end
        close_start = -1
        while search < length:
            if text[search] == "\n":
                nxt = search + 1
                while nxt < length and text[nxt] in " \t\r":
                    nxt += 1
                if nxt < length and text[nxt] == "\n":
                    break
                search += 1
                continue
            if text[search] != "`":
                search += 1
                continue
            cand_end = search
            while cand_end < length and text[cand_end] == "`":
                cand_end += 1
            if cand_end - search == tick_len:
                close_start = search
                break
            search = cand_end
        if close_start == -1:
            pos = run_end
            continue
        inner = text[run_end:close_start]
        redacted = _sanitize_code_span_body(inner, decode_json_strings=decode_json_strings)
        if redacted != inner:
            ticks = "`" * tick_len
            parts.append(text[cursor:pos])
            parts.append(f"{ticks}{redacted}{ticks}")
            cursor = close_start + tick_len
        pos = close_start + tick_len
    if cursor == 0:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_EVAL_WORKSPACE_ROOT = re.compile(
    r"""(?<![^\s(\["'`=])(?:file://)?/(?:[^/\s<>()\[\]"'`|]+/)*"""
    r"""playbook-eval-[a-z0-9_]+(?=$|[/\s<>()\[\]"'`|])"""
)


def _decoded_variants(value: str, *, max_depth: int = 3) -> set[str]:
    """Return value plus bounded composed percent/HTML-decoded and control-stripped variants."""
    seen = {value}
    frontier = [value]
    for _ in range(max_depth):
        next_frontier: list[str] = []
        for item in frontier:
            for candidate in (
                unquote(item),
                html_unescape(item),
                _CONTROL_CHARS.sub("", item),
            ):
                if candidate not in seen:
                    seen.add(candidate)
                    next_frontier.append(candidate)
        if not next_frontier:
            break
        frontier = next_frontier
    return seen


class ExcerptSanitizer:
    """Redact credentials and local evaluation workspace roots before truncation."""

    def __init__(self) -> None:
        self._secrets = sorted(
            {
                value
                for key, value in os.environ.items()
                if value and key.upper() not in _TOKEN_CONFIG_NAMES and _SECRET_NAME.search(key)
            },
            key=len,
            reverse=True,
        )

    def _omitted(self, limit: int) -> str:
        return (
            _OMITTED_EXCERPT
            if len(_OMITTED_EXCERPT) <= limit
            else _OMITTED_EXCERPT[: limit - 1] + "…"
        )

    def text(self, value: object, limit: int = 400) -> str | None:
        if not isinstance(value, str) or not value:
            return None
        if len(value) > _MAX_STRUCTURED_SANITIZE_CHARS:
            return self._omitted(limit)
        value = _CONTROL_CHARS.sub("", value)
        if not value:
            return None
        value = _EVAL_WORKSPACE_ROOT.sub("[sandbox]", value)
        try:
            value = _redact_fenced_blocks(value)
            value = _redact_inline_code_spans(value)
            value = _redact_markdown_blockquotes(value)
            value = _redact_yaml_credentials(value)
            value = _redact_embedded_json(value)
            value = _redact_xml_credentials(value)
            value = _redact_cli_secrets(value)
            value = _redact_odbc_braced_secrets(value)
            value = _redact_dotted_properties(value)
            value = _redact_pgpass_lines(value)
            value = _redact_netrc_passwords(value)
        except _UnsafeExcerptError:
            return self._omitted(limit)
        for pattern in _SECRET_PATTERNS:
            value = pattern.sub("[redacted]", value)
        value = _STANDALONE_BASIC_AUTH.sub(_redact_standalone_basic_auth, value)
        value = redact_unsafe_urls_in_text(value, is_safe_url=self._is_safe_url)
        value = _SINGLE_LINE_KV.sub(_redact_single_line_kv, value)
        for secret in self._secrets:
            value = value.replace(secret, "[redacted]")
        value = _CONTROL_CHARS.sub("", value)
        if self.contains_known_secret(value):
            return self._omitted(limit)
        result = value if len(value) <= limit else value[: limit - 1] + "…"
        if self.contains_known_secret(result):
            return self._omitted(limit)
        return result

    def _is_safe_url(self, value: str) -> bool:
        return self.safe_url(value) is not None

    def contains_known_secret(self, value: str) -> bool:
        """Return True when value (or composed percent/HTML-decoded forms) embeds an env secret."""
        if not value or not self._secrets:
            return False
        candidates = _decoded_variants(value)
        return any(secret in cand for cand in candidates for secret in self._secrets)

    def safe_url(self, value: object) -> str | None:
        """Return url only when it is a safe public URL free of known or patterned secrets."""
        if not isinstance(value, str) or not value:
            return None
        if not is_safe_public_url(value) or self.contains_known_secret(value):
            return None
        candidates = _decoded_variants(value)
        if any(pattern.search(cand) for cand in candidates for pattern in _SECRET_PATTERNS):
            return None
        try:
            if any(_redact_netrc_passwords(cand) != cand for cand in candidates):
                return None
        except _UnsafeExcerptError:
            return None
        if any(
            _is_basic_auth_credential(match.group("blob"))
            for cand in candidates
            for match in _STANDALONE_BASIC_AUTH.finditer(cand)
        ):
            return None
        return value

    def has_sensitive_content(self, value: str) -> bool:
        """Return True if value would be redacted or omitted by ExcerptSanitizer."""
        if not value:
            return False
        if self.contains_known_secret(value):
            return True
        sanitized = self.text(value, limit=max(len(value) + 64, 400))
        if sanitized is None:
            return True
        normalized = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", value)
        return sanitized != normalized


def trace_count(trace: object, key: str) -> int:
    """Read an optional nonnegative trace counter."""
    value = trace.get(key) if isinstance(trace, dict) else None
    return value if type(value) is int and value >= 0 else 0


def validate_trial(
    row: TaskResultRecord,
    sanitize: ExcerptSanitizer | None = None,
    *,
    metrics_schema_version: str = METRICS_SCHEMA_VERSION,
) -> None:
    """Check persisted fields used by reporting and metric aggregation."""
    trace = row.trace_json
    invalid = [
        field
        for field in ("assertion_outcomes", "tool_calls", "tool_call_facts")
        if field in trace
        and (
            not isinstance(trace[field], list)
            or not all(isinstance(item, dict) for item in trace[field])
        )
    ]
    valid_call_lists: dict[str, list[dict[str, object]]] = {}
    for field in ("tool_calls", "tool_call_facts"):
        entries = trace.get(field)
        if isinstance(entries, list) and all(isinstance(item, dict) for item in entries):
            flags_valid = True
            for item in entries:
                if "is_error" in item and type(item["is_error"]) is not bool:
                    invalid.append(f"{field}.is_error")
                    flags_valid = False
                    break
                if "arguments_valid" in item and type(item["arguments_valid"]) is not bool:
                    invalid.append(f"{field}.arguments_valid")
                    flags_valid = False
                    break
            if flags_valid:
                valid_call_lists[field] = entries
            if row.tool_calls_total >= 0 and len(entries) > row.tool_calls_total:
                invalid.append(f"{field} exceeds tool_calls_total")
    if "tool_calls" in valid_call_lists and "tool_call_facts" in valid_call_lists:
        raw_calls = valid_call_lists["tool_calls"]
        raw_facts = valid_call_lists["tool_call_facts"]
        shorter, longer = (
            (raw_calls, raw_facts) if len(raw_calls) <= len(raw_facts) else (raw_facts, raw_calls)
        )
        if any(
            (left.get("tool"), left.get("is_error") is True)
            != (right.get("tool"), right.get("is_error") is True)
            for left, right in zip(shorter, longer, strict=False)
        ):
            invalid.append("tool_calls contradicts tool_call_facts")
    if row.passed_one_shot and row.status != "ok":
        invalid.append("passed_one_shot requires status=ok")
    outcomes = trace.get("assertion_outcomes")
    outcomes_valid = False
    outcome_passes: list[bool] = []
    if isinstance(outcomes, list) and all(isinstance(item, dict) for item in outcomes):
        outcomes_valid = True
        for item in outcomes:
            passed_flag = item.get("passed")
            if type(passed_flag) is not bool:
                invalid.append("assertion_outcomes.passed")
                outcomes_valid = False
                break
            outcome_passes.append(passed_flag)
    if outcomes_valid:
        expected_passed = row.status == "ok" and all(outcome_passes)
        if row.passed_one_shot != expected_passed:
            invalid.append(
                "passed_one_shot contradicts failed assertion_outcomes"
                if row.passed_one_shot
                else "passed_one_shot contradicts assertion_outcomes"
            )
    if "passed_all" in trace:
        passed_all = trace["passed_all"]
        if type(passed_all) is not bool:
            invalid.append("passed_all")
        else:
            if passed_all and row.status != "ok":
                invalid.append("passed_all requires status=ok")
            if passed_all != row.passed_one_shot:
                invalid.append("passed_all contradicts passed_one_shot")
            if outcomes_valid:
                expected_passed_all = row.status == "ok" and all(outcome_passes)
                if passed_all != expected_passed_all:
                    invalid.append("passed_all contradicts assertion_outcomes")
    if "judge_usage" in trace:
        raw_judge_usage = trace["judge_usage"]
        if not isinstance(raw_judge_usage, dict):
            invalid.append("judge_usage")
        else:
            try:
                TrialUsage.model_validate(raw_judge_usage)
            except ValidationError:
                invalid.append("judge_usage")
    for count_field, rate_field in (
        ("tool_calls_selection_correct", "tool_selection_accuracy"),
        ("tool_calls_argument_valid", "argument_validity_rate"),
    ):
        count_valid = False
        if count_field in trace:
            count = trace[count_field]
            if type(count) is not int or not 0 <= count <= row.tool_calls_total:
                invalid.append(count_field)
            elif count < row.tool_calls_correct:
                invalid.append(f"{count_field} < tool_calls_correct")
            else:
                count_valid = True
        if rate_field in trace:
            rate = trace[rate_field]
            if type(rate) not in (int, float) or not 0 <= rate <= 1:
                invalid.append(rate_field)
            elif row.tool_calls_total > 0:
                if count_valid:
                    if not isclose(
                        float(rate),
                        trace[count_field] / row.tool_calls_total,
                        rel_tol=1e-9,
                        abs_tol=1e-9,
                    ):
                        invalid.append(f"{rate_field} contradicts {count_field}")
                elif count_field not in trace:
                    scaled = float(rate) * row.tool_calls_total
                    reconstructed = round(scaled)
                    if not isclose(scaled, reconstructed, rel_tol=1e-9, abs_tol=1e-6):
                        invalid.append(f"{rate_field} non-integer tool count")
                    elif reconstructed < row.tool_calls_correct:
                        invalid.append(f"{rate_field} < tool_calls_correct")
    if (
        "tool_call_facts" in valid_call_lists
        and row.tool_calls_total > 0
        and 0 <= row.tool_calls_correct <= row.tool_calls_total
    ):
        facts = valid_call_lists["tool_call_facts"]
        min_arg_valid = sum(1 for item in facts if item.get("arguments_valid") is True)
        max_arg_valid = row.tool_calls_total - sum(
            1 for item in facts if item.get("arguments_valid") is False
        )
        if row.tool_calls_correct > max_arg_valid:
            invalid.append("tool_calls_correct contradicts tool_call_facts.arguments_valid")
        if (
            "tool_calls_argument_valid" in trace
            and type(trace["tool_calls_argument_valid"]) is int
            and not min_arg_valid <= trace["tool_calls_argument_valid"] <= max_arg_valid
        ):
            invalid.append("tool_calls_argument_valid contradicts tool_call_facts.arguments_valid")
        if (
            "argument_validity_rate" in trace
            and type(trace["argument_validity_rate"]) in (int, float)
            and 0 <= trace["argument_validity_rate"] <= 1
        ):
            rate_val = float(trace["argument_validity_rate"])
            scaled_arg_valid = rate_val * row.tool_calls_total
            reconstructed_arg_valid = round(scaled_arg_valid)
            if (
                isclose(scaled_arg_valid, reconstructed_arg_valid, rel_tol=1e-9, abs_tol=1e-6)
                and not min_arg_valid <= reconstructed_arg_valid <= max_arg_valid
            ):
                invalid.append("argument_validity_rate contradicts tool_call_facts.arguments_valid")
    intent_source = trace.get("intent_score_source")
    intent = trace.get("intent_score_value")
    judge_status = trace.get("judge_status")
    if "intent_score_source" in trace and intent_source not in (
        "missing",
        "deterministic",
        "judge",
    ):
        invalid.append("intent_score_source")
    if intent is not None and (type(intent) not in (int, float) or not 0 <= intent <= 1):
        invalid.append("intent_score_value")
    elif intent_source == "missing" and intent is not None:
        invalid.append("intent_score_source=missing contradicts intent_score_value")
    elif intent_source in ("deterministic", "judge") and intent is None:
        invalid.append("intent_score_source requires intent_score_value")
    raw_judge_error = trace.get("judge_error")
    has_judge_error = (isinstance(raw_judge_error, str) and bool(raw_judge_error.strip())) or (
        raw_judge_error is not None
        and not isinstance(raw_judge_error, str)
        and bool(raw_judge_error)
    )
    if row.status != "ok":
        if intent_source in ("judge", "deterministic"):
            invalid.append(f"status={row.status} contradicts intent_score_source={intent_source}")
        elif intent is not None:
            invalid.append(f"status={row.status} contradicts intent_score_value")
    if judge_status in ("error", "timeout", "budget_aborted", "skipped"):
        if intent_source in ("judge", "deterministic"):
            invalid.append(f"judge_status contradicts intent_score_source={intent_source}")
        elif intent_source is None and intent is not None:
            invalid.append("judge_status contradicts intent_score_value")
    elif has_judge_error:
        if intent_source in ("judge", "deterministic"):
            invalid.append(f"judge_error contradicts intent_score_source={intent_source}")
        elif intent_source is None and intent is not None:
            invalid.append("judge_error contradicts intent_score_value")
    if not 0 <= row.intent_fulfillment_score <= 1:
        invalid.append("intent_fulfillment_score")
    else:
        if (
            intent_source != "missing"
            and intent is not None
            and type(intent) in (int, float)
            and 0 <= intent <= 1
            and not isclose(
                float(row.intent_fulfillment_score), float(intent), rel_tol=1e-9, abs_tol=1e-6
            )
        ):
            invalid.append("intent_fulfillment_score contradicts intent_score_value")
        raw_judge = trace.get("judge")
        if isinstance(raw_judge, dict) and "weighted_score" in raw_judge:
            weighted = raw_judge["weighted_score"]
            score_active = intent_source in ("judge", "deterministic") or (
                intent_source is None
                and judge_status not in ("error", "timeout", "budget_aborted", "skipped")
                and not has_judge_error
            )
            if type(weighted) not in (int, float) or not 0 <= weighted <= 1:
                if score_active:
                    invalid.append("judge.weighted_score")
            elif score_active:
                if (
                    intent is not None
                    and type(intent) in (int, float)
                    and 0 <= intent <= 1
                    and not isclose(float(intent), float(weighted), rel_tol=1e-9, abs_tol=1e-6)
                ):
                    invalid.append("intent_score_value contradicts judge.weighted_score")
                if not isclose(
                    float(row.intent_fulfillment_score),
                    float(weighted),
                    rel_tol=1e-9,
                    abs_tol=1e-6,
                ):
                    invalid.append("intent_fulfillment_score contradicts judge.weighted_score")
    invalid.extend(
        field
        for field in (
            "trial_index",
            "tool_calls_total",
            "input_tokens",
            "output_tokens",
            "reasoning_output_tokens",
            "latency_ms",
            "turns",
            "error_count",
        )
        if getattr(row, field) < 0
    )
    if not 0 <= row.cached_input_tokens <= row.input_tokens:
        invalid.append("cached_input_tokens")
    cache_write = trace.get("cache_write_input_tokens", 0)
    if type(cache_write) is not int or cache_write < 0:
        invalid.append("cache_write_input_tokens")
    elif row.cached_input_tokens + cache_write > row.input_tokens:
        invalid.append("cached_input_tokens + cache_write_input_tokens > input_tokens")
    if row.reasoning_output_tokens > row.output_tokens:
        invalid.append("reasoning_output_tokens > output_tokens")
    for field in ("tool_calls_correct", "tool_calls_redundant"):
        if not 0 <= getattr(row, field) <= row.tool_calls_total:
            invalid.append(field)
    if 0 <= row.tool_calls_correct <= row.tool_calls_total:
        tool_errors = row.tool_calls_total - row.tool_calls_correct
        if row.error_count < tool_errors:
            invalid.append("error_count < tool_calls_total - tool_calls_correct")
        elif metrics_schema_version == METRICS_SCHEMA_VERSION:
            if outcomes_valid:
                expected_errors = (
                    tool_errors + sum(not flag for flag in outcome_passes) + int(row.status != "ok")
                )
                if row.error_count != expected_errors:
                    invalid.append("error_count contradicts tool_calls/assertion_outcomes/status")
            elif row.error_count < tool_errors + int(row.status != "ok"):
                invalid.append("error_count < tool_errors + runner_failure")
            elif row.status == "ok" and row.passed_one_shot and row.error_count != tool_errors:
                invalid.append("error_count contradicts passing trial")
    raw_breakdown = trace.get("input_token_breakdown")
    if raw_breakdown is not None:
        if not isinstance(raw_breakdown, dict):
            invalid.append("input_token_breakdown")
        else:
            try:
                parsed_breakdown = InputTokenBreakdown.model_validate(raw_breakdown)
            except ValidationError:
                invalid.append("input_token_breakdown")
            else:
                component_total = (
                    (parsed_breakdown.system_prompt_tokens or 0)
                    + (parsed_breakdown.tool_schema_tokens or 0)
                    + (parsed_breakdown.history_tokens or 0)
                )
                if parsed_breakdown.source == "measured" and component_total > row.input_tokens:
                    invalid.append("input_token_breakdown > input_tokens")
    if invalid:
        cleaner = sanitize if sanitize is not None else ExcerptSanitizer()
        safe_task_id = cleaner.text(row.task_id, 120) or "[redacted]"
        raise ReportError(
            f"Invalid trial fields ({', '.join(invalid)}) for run {row.run_id!r}, "
            f"variant {row.variant_id!r}, task {safe_task_id!r}, trial {row.trial_index!r}."
        )


def aggregate_input_breakdown(
    rows: Sequence[TaskResultRecord],
) -> tuple[InputBreakdownSource, int | None, int | None, int | None]:
    """Sum input token components when every trial records a valid count."""
    if not rows:
        return "unavailable", None, None, None
    totals: list[int | None] = []
    sources: set[str] = set()
    for field in ("system_prompt_tokens", "tool_schema_tokens", "history_tokens"):
        field_total = 0
        field_sources: set[str] = set()
        available = True
        for row in rows:
            raw = row.trace_json.get("input_token_breakdown")
            if not isinstance(raw, dict):
                available = False
                break
            value = raw.get(field)
            if type(value) is not int or value < 0:
                available = False
                break
            field_total += value
            field_sources.add(str(raw.get("source")))
        if available:
            totals.append(field_total)
            sources.update(field_sources)
        else:
            totals.append(None)
    source: InputBreakdownSource
    if not sources:
        source = "unavailable"
    elif sources == {"measured"}:
        source = "measured"
    else:
        source = "estimated"
    return source, totals[0], totals[1], totals[2]


def summarize_traces(
    rows: Sequence[TaskResultRecord], categories: dict[str, str], sanitize: ExcerptSanitizer
) -> tuple[dict[str, int], list[FailureExcerpt], list[SuccessExcerpt], dict[str, int]]:
    """Count failures and preserve bounded examples across categories."""
    taxonomy: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    examples: list[FailureExcerpt] = []
    overflow: list[FailureExcerpt] = []
    successes: dict[str, SuccessExcerpt] = {}
    success_overflow: list[SuccessExcerpt] = []
    for row in rows:
        trace = row.trace_json
        raw_calls = trace.get("tool_calls")
        raw_facts = trace.get("tool_call_facts")
        call_list = raw_calls if isinstance(raw_calls, list) else []
        fact_list = raw_facts if isinstance(raw_facts, list) else []
        calls = fact_list if len(fact_list) > len(call_list) else call_list
        by_name: Counter[str] = Counter()
        tool_error = False
        for call in calls:
            if isinstance(call, dict):
                name = sanitize.text(call.get("tool"), 80) or "unknown"
                is_error = call.get("is_error") is True
                by_name[name + (" (error)" if is_error else "")] += 1
                tool_error |= is_error
        tools.update(by_name)
        failed = [
            item
            for item in trace.get("assertion_outcomes", [])
            if isinstance(item, dict) and item.get("passed") is False
        ]
        modes = []
        if failed or (row.status == "ok" and not row.passed_one_shot):
            modes.append("assertion_failure")
        has_tool_error = (
            row.tool_calls_total > row.tool_calls_correct
            if row.tool_calls_total > 0
            else tool_error
        )
        if has_tool_error:
            modes.append("tool_error")
        if row.status != "ok":
            modes.append("runner_error" if row.status == "error" else row.status)
        judge_status = trace.get("judge_status")
        if judge_status in ("error", "timeout", "budget_aborted") or trace.get("judge_error"):
            modes.append("judge_error")
        if not modes:
            category = categories[row.task_id]
            if len(successes) == 3 or (category in successes and len(success_overflow) == 3):
                continue
            raw_intent = intent_score_for_trial(row)
            example = SuccessExcerpt(
                task_id=sanitize.text(row.task_id, 120) or "unknown",
                category=sanitize.text(category, 120) or "unknown",
                trial_index=row.trial_index,
                turns=row.turns,
                total_tokens=row.input_tokens + row.output_tokens,
                latency_ms=row.latency_ms,
                tool_calls_summary=dict(by_name.most_common(8)),
                judge_status=sanitize.text(judge_status, 80),
                intent_score=float(raw_intent) if raw_intent is not None else None,
                output_excerpt=sanitize.text(trace.get("final_output")),
            )
            if category in successes:
                success_overflow.append(example)
            else:
                successes[category] = example
            continue
        novel = any(mode not in taxonomy for mode in modes)
        taxonomy.update(modes)
        sample = examples if novel else overflow
        if len(sample) >= 6:
            continue
        sample.append(
            FailureExcerpt(
                task_id=sanitize.text(row.task_id, 120) or "unknown",
                category=categories[row.task_id],
                trial_index=row.trial_index,
                status=row.status,
                failure_categories=modes,
                error_message=sanitize.text(row.error_message or trace.get("error_message")),
                failed_assertions=[
                    f"{sanitize.text(item.get('kind'), 80) or 'unknown'}: "
                    f"{sanitize.text(item.get('detail'), 140) or 'N/A'}"
                    for item in failed[:5]
                ],
                tool_calls_summary=dict(by_name.most_common(8)),
                judge_status=sanitize.text(judge_status, 80),
                judge_error=sanitize.text(trace.get("judge_error")),
                output_excerpt=sanitize.text(trace.get("final_output")),
            )
        )
    return (
        dict(taxonomy),
        (examples + overflow)[:6],
        [*successes.values(), *success_overflow][:3],
        dict(tools),
    )


def pareto_entries(metrics: Sequence[VariantMetrics]) -> list[ParetoEntry]:
    """Build the pass-rate/token frontier, retaining identical points."""
    return [
        ParetoEntry(
            variant_id=item.variant_id,
            one_shot_pass_rate=item.one_shot_pass_rate,
            total_tokens=item.total_tokens,
            estimated_cost_usd=item.estimated_cost_usd,
            accuracy_per_1k_tokens=item.accuracy_per_1k_tokens,
            is_pareto_optimal=not any(
                other.one_shot_pass_rate >= item.one_shot_pass_rate
                and other.total_tokens <= item.total_tokens
                and (
                    other.one_shot_pass_rate > item.one_shot_pass_rate
                    or other.total_tokens < item.total_tokens
                )
                for other in metrics
            ),
        )
        for item in metrics
    ]


def ablation_effect(variant: VariantReportData) -> AblationEffect:
    """Extract absolute changes under the evaluator's baseline matching rules."""
    delta = variant.metrics.delta_vs_baseline
    return AblationEffect(
        variant_id=variant.variant_id,
        dimension_codes=[_DIMENSION_CODES[d] for d in variant.target_dimensions],
        target_dimensions=variant.target_dimensions,
        baseline_comparable=variant.baseline_comparable,
        delta_pass_rate=delta.get("one_shot_pass_rate"),
        delta_tool_accuracy=delta.get("tool_call_accuracy"),
        delta_error_rate=delta.get("error_rate"),
        delta_intent_rate=delta.get("intent_fulfillment_rate"),
        token_savings_pct=variant.metrics.token_savings_pct,
        delta_cost_usd=delta.get("estimated_cost_usd"),
        delta_accuracy_per_1k_tokens=delta.get("accuracy_per_1k_tokens"),
    )


def scenario_recommendations(
    comparable_metrics: Sequence[VariantMetrics], frontier: Sequence[ParetoEntry]
) -> list[Recommendation]:
    """Choose each scenario winner among comparable trials, preferring successful variants."""
    if not frontier:
        return []
    candidates = [item for item in comparable_metrics if item.one_shot_pass_rate > 0]
    pool = candidates or comparable_metrics
    choices: list[tuple[Scenario, VariantMetrics, str]] = [
        (
            "high_accuracy",
            min(
                pool,
                key=lambda x: (
                    -x.one_shot_pass_rate,
                    x.estimated_cost_usd,
                    x.total_tokens,
                    x.variant_id,
                ),
            ),
            "Highest observed pass rate, breaking ties by estimated cost and token use.",
        ),
        (
            "balanced",
            min(
                pool,
                key=lambda x: (
                    -x.accuracy_per_1k_tokens,
                    -x.one_shot_pass_rate,
                    x.estimated_cost_usd,
                    x.total_tokens,
                    x.variant_id,
                ),
            ),
            "Most successful trials per 1,000 tokens among comparable variants.",
        ),
        (
            "cost_sensitive",
            min(
                pool,
                key=lambda x: (
                    x.estimated_cost_usd,
                    x.total_tokens,
                    -x.one_shot_pass_rate,
                    x.variant_id,
                ),
            ),
            "Lowest historical estimated cost, breaking ties by token use.",
        ),
    ]
    return [
        Recommendation(
            scenario=scenario,
            variant_id=item.variant_id,
            rationale=rationale,
            key_metrics={
                "one_shot_pass_rate": item.one_shot_pass_rate,
                "total_tokens": item.total_tokens,
                "estimated_cost_usd": item.estimated_cost_usd,
                "accuracy_per_1k_tokens": item.accuracy_per_1k_tokens,
            },
        )
        for scenario, item, rationale in choices
    ]
