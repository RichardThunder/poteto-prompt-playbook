"""Stable D1-D8 definitions and English/Chinese signals used for classification."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from playbook.storage.models import TechniqueDimension

_PASSAGES = re.compile(
    r"\r?\n\s*\r?\n+|\r?\n(?=\s*(?:[-*#]|\d+[.)])\s)|(?<=[.!?。\uFF01\uFF1F])\s+"
)
_BLANK_LINE = re.compile(r"\r?\n[ \t]*\r?\n")
_QUALIFIER = re.compile(
    r"\s*(?:(?:if|when|whenever|except|unless|however|otherwise|only (?:when|if)|do not|"
    r"don['\u2019]t|never|but|instead)\b|如果|若|当|除非|但是|但|不过|否则|例外|不要|仅当|仅在)",
    re.IGNORECASE,
)


def _fenced_block_spans(text: str) -> list[tuple[int, int]]:
    """Find CommonMark fenced code blocks (supporting CRLF, >= length closers, and info rules)."""
    spans: list[tuple[int, int]] = []
    open_char = ""
    open_len = 0
    block_start = -1
    pos = 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        line_end = pos + len(line)
        if not open_char:
            match = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", stripped)
            if match:
                fence, info = match.group(1), match.group(2)
                if fence[0] == "~" or "`" not in info:
                    open_char, open_len, block_start = fence[0], len(fence), pos
        else:
            close = re.match(
                rf"^[ \t]{{0,3}}({re.escape(open_char)}{{{open_len},}})[ \t]*$",
                stripped,
            )
            if close:
                spans.append((block_start, pos + len(stripped)))
                open_char = ""
        pos = line_end
    if open_char:
        spans.append((block_start, len(text)))
    return spans


def _code_spans(text: str) -> list[tuple[int, int]]:
    """Locate CommonMark fenced blocks and matching-length inline code spans within paragraphs."""
    spans: list[tuple[int, int]] = []
    fenced = _fenced_block_spans(text)
    prose_segments: list[tuple[int, int]] = []
    cursor = 0
    for start, end in fenced:
        if cursor < start:
            prose_segments.append((cursor, start))
        spans.append((start, end))
        cursor = end
    if cursor < len(text):
        prose_segments.append((cursor, len(text)))

    for seg_start, seg_end in prose_segments:
        para_start = seg_start
        for blank in _BLANK_LINE.finditer(text, seg_start, seg_end):
            spans.extend(_inline_code_spans_in_paragraph(text, para_start, blank.start()))
            para_start = blank.end()
        spans.extend(_inline_code_spans_in_paragraph(text, para_start, seg_end))

    spans.sort()
    return spans


def _inline_code_spans_in_paragraph(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Find CommonMark inline code spans by exact backtick-run length inside one paragraph."""
    spans: list[tuple[int, int]] = []
    pos = start
    while pos < end:
        tick = text.find("`", pos, end)
        if tick < 0:
            break
        run_end = tick
        while run_end < end and text[run_end] == "`":
            run_end += 1
        run_len = run_end - tick
        search = run_end
        matched_end = -1
        while search < end:
            close = text.find("`", search, end)
            if close < 0:
                break
            close_end = close
            while close_end < end and text[close_end] == "`":
                close_end += 1
            if close_end - close == run_len:
                matched_end = close_end
                break
            search = close_end
        if matched_end >= 0:
            spans.append((tick, matched_end))
            pos = matched_end
        else:
            pos = run_end
    return spans


def _passage_separators(text: str) -> list[re.Match[str]]:
    """Find passage boundaries outside fenced and inline code spans."""
    code_spans = _code_spans(text)
    return [
        sep
        for sep in _PASSAGES.finditer(text)
        if not any(start <= sep.start() < end for start, end in code_spans)
    ]


def has_following_qualifier(text: str, end: int) -> bool:
    """Return True when a passage end is immediately followed by a qualifying clause."""
    pos = end
    while pos < len(text) and text[pos] in ".!?\u3002\uff01\uff1f":
        pos += 1
    separator = _PASSAGES.match(text, pos)
    return separator is not None and _QUALIFIER.match(text, separator.end()) is not None


def qualifier_clauses(text: str) -> tuple[str, ...]:
    """Return every qualifying clause that follows a sentence boundary inside `text`."""
    boundaries = _passage_separators(text)
    clauses: list[str] = []
    for index, sep in enumerate(boundaries):
        if _QUALIFIER.match(text, sep.end()) is not None:
            clause_end = boundaries[index + 1].start() if index + 1 < len(boundaries) else len(text)
            clause = text[sep.end() : clause_end].strip()
            if clause:
                clauses.append(clause)
    return tuple(clauses)


def _strip_sentence_exclamation(text: str) -> str:
    """Strip sentence-ending '!' in prose while preserving '!' in code spans or unary ops."""
    spans = _code_spans(text)
    out: list[str] = []
    cursor = 0
    for start, end in spans:
        segment = text[cursor:start]
        if cursor > 0:
            segment = re.sub(r"^!+(?=[\s\"'\u201d\u2019)\]*_]*(?:$|\s))", "", segment)
        segment = re.sub(r"(?<=[^\s(\[{=,:;])!+(?=[\s\"'\u201d\u2019)\]*_]*(?:$|\s))", "", segment)
        out.append(segment)
        out.append(text[start:end])
        cursor = end
    tail = text[cursor:]
    if cursor > 0:
        tail = re.sub(r"^!+(?=[\s\"'\u201d\u2019)\]*_]*(?:$|\s))", "", tail)
    tail = re.sub(r"(?<=[^\s(\[{=,:;])!+(?=[\s\"'\u201d\u2019)\]*_]*(?:$|\s))", "", tail)
    out.append(tail)
    return "".join(out)


def _normalize_clause(text: str) -> str:
    cleaned = _strip_sentence_exclamation(text.casefold())
    spaced = re.sub(r"(<=|>=|!=|==|[<>=≤≥≠!])", r" \1 ", cleaned)
    return re.sub(r"[^\w\u4e00-\u9fff<>!=≤≥≠]+", " ", spaced).strip()


def rule_preserves_qualifiers(quote: str, rule: str) -> bool:
    """Verify `rule` preserves every qualifying clause verbatim (preserving polarity)."""
    clauses = qualifier_clauses(quote)
    if not clauses:
        return True
    normalized_rule = _normalize_clause(rule)
    return all(_normalize_clause(clause) in normalized_rule for clause in clauses)


def contains_qualifier_marker(text: str) -> bool:
    """Return True when a rule explicitly expresses a condition, exception, or negation."""
    return (
        re.search(
            r"(?:\b(?:if|when|whenever|except|unless|however|otherwise|only (?:when|if)|"
            r"do not|don['\u2019]t|never|but|instead)\b|"
            r"如果|若|当|除非|但是|但|不过|否则|例外|不要|仅当|仅在)",
            text,
            re.IGNORECASE,
        )
        is not None
    )


def passages(text: str) -> Iterator[str]:
    start = 0
    for separator in _passage_separators(text):
        if not _QUALIFIER.match(text, separator.end()):
            yield text[start : separator.start()].strip()
            start = separator.end()
    yield text[start:].strip()


_PROMPT_DOMAIN = re.compile(
    r"\b(?:LLMs?|language models?|prompts?|system instructions?|ChatGPT|Claude Code|Codex)\b"
    r"|提示词|大模型|系统指令",
    re.IGNORECASE,
)
_EXPLICIT_PROMPT_OBJECT = re.compile(
    r"\b(?:system prompts?|prompts?|system instructions?)\b|提示词|系统指令",
    re.IGNORECASE,
)
_PROMPT_FORMAT_TARGET = re.compile(
    r"(?:\b(?:in|for|inside|within|structure|organize|format|delimit|separate)\s+"
    r"(?:(?:the|your|a)\s+)?"
    r"(?:(?:sections?|parts?|blocks?|content|start|beginning|top|end|header|body)\s+of\s+)?"
    r"(?:(?:the|your|a)\s+)?(?:system\s+)?(?:prompts?|system instructions?)\b|"
    r"\bat\s+(?:(?:the|your)\s+)?"
    r"(?:start|beginning|top|end|header|body)\s+of\s+"
    r"(?:(?:the|your|a)\s+)?(?:system\s+)?(?:prompts?|system instructions?)\b|"
    r"(?:提示词|系统指令)中)",
    re.IGNORECASE,
)
_WRITING_DOMAIN = re.compile(r"\b(?:newsletters?|blogs?|websites?)\b|博客|网站|简报", re.IGNORECASE)
_FORMAT_SIGNAL = re.compile(r"^(?:xml|markdown) ", re.IGNORECASE)
_DELEGATION_MECHANISM = re.compile(
    r"\b(?:isolat\w*|contexts?|permissions?|worktrees?|sandboxes?|sandbox|read[- ]only|"
    r"contracts?|handoffs?|return[- ]protocols?)\b|隔离|上下文|权限|工作树|沙箱|只读|回传|交接",
    re.IGNORECASE,
)
_NON_LLM_CACHE = re.compile(
    r"\b(?:browser|HTTP|CDN|Redis|app(?:lication)?) cach\w*\b|浏览器缓存|应用缓存",
    re.IGNORECASE,
)
_CACHE_DOMAIN = re.compile(
    r"\b(?:prefix(?:es)?|contexts?|prompt cach\w*)\b|上下文|静态前缀|提示词缓存",
    re.IGNORECASE,
)
_EXPLICIT_LLM_CACHE = re.compile(
    r"\b(?:LLM|prompt|context|prefix|language model) cach\w*\b|提示词缓存|上下文缓存",
    re.IGNORECASE,
)
_CACHE_HIT = re.compile(r"^(?:cache hits?|缓存命中)$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class DimensionSpec:
    code: Literal["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"]
    dimension: TechniqueDimension
    label: str
    definition: str
    patterns: tuple[str, ...]

    def signals(self, text: str, *, context: str = "") -> tuple[str, ...]:
        matches = tuple(
            match.group().casefold()
            for pattern in self.patterns
            if (match := re.search(pattern, text, re.IGNORECASE))
        )

        if self.code == "D1" and (
            (_WRITING_DOMAIN.search(text) and not _PROMPT_FORMAT_TARGET.search(text))
            or not (_EXPLICIT_PROMPT_OBJECT.search(text) or _PROMPT_DOMAIN.search(context or text))
        ):
            return tuple(signal for signal in matches if not _FORMAT_SIGNAL.match(signal))
        if self.code == "D4" and not _DELEGATION_MECHANISM.search(text):
            return ()
        if self.code == "D5":
            if _NON_LLM_CACHE.search(text) and not _EXPLICIT_LLM_CACHE.search(text):
                return ()
            if not (
                _PROMPT_DOMAIN.search(context or text) or _CACHE_DOMAIN.search(context or text)
            ):
                return tuple(signal for signal in matches if not _CACHE_HIT.fullmatch(signal))
        return matches


DIMENSIONS = (
    DimensionSpec(
        "D1",
        "prompt_text",
        "提示词文本与结构",
        "Revise the wording, structure, constraints, or in-context examples of the prompt.",
        (
            r"\bfew[- ]shot\b",
            r"\bprompt (?:compression|wording|structure|templates?|constraints?)\b",
            r"\b(?:compress|shorten|structure|rewrite|clarify) "
            r"(?:the |your )?(?:system )?prompts?\b",
            r"\b(?:XML|Markdown) (?:tags|sections|headings)\b",
            r"提示词(?:压缩|精简|结构|约束)|少样本示例",
        ),
    ),
    DimensionSpec(
        "D2",
        "tool_calling",
        "工具调用",
        "Define tool selection, arguments, tool result handling, or failure recovery.",
        (
            r"\btool (?:calling|calls?|schemas?|selection|descriptions?|arguments?|outputs?)\b",
            r"\b(?:function calling|function schemas?|MCP tools?)\b",
            r"工具(?:调用|选择|参数|描述|返回|结果)",
        ),
    ),
    DimensionSpec(
        "D3",
        "cot_reasoning",
        "推理优化",
        "Allocate reasoning effort and use explicit checks when the task warrants them.",
        (
            r"\b(?:chain[- ]of[- ]thought|CoT|structured reasoning)\b",
            r"\breasoning (?:budget|effort|steps|tokens)\b",
            r"\bself[- ]checks?\b",
            r"思考预算|推理(?:预算|步骤|强度)|链式思考|按需推理",
        ),
    ),
    DimensionSpec(
        "D4",
        "subagent_isolation",
        "子 Agent 隔离",
        "Limit delegated context, permissions, workspaces, and returned results.",
        (
            r"\bsub[- ]?agents?\b",
            r"\b(?:isolated worktrees?|delegated context|delegation contracts?)\b",
            r"子\s*(?:Agent|代理|智能体)|委派(?:权限|上下文|结果)",
        ),
    ),
    DimensionSpec(
        "D5",
        "context_cache",
        "上下文与缓存",
        "Increase reuse of stable prompt prefixes or reduce carried conversation context.",
        (
            r"\b(?:prompt cach(?:e|es|ing)|cache hits?|static prefixes|static prefix)\b",
            r"\b(?:context|history) (?:compaction|compression|summarization)\b",
            r"\bcompact (?:the )?(?:context|history|conversation)\b",
            r"上下文(?:压缩|管理)|提示词缓存|缓存命中|静态前缀",
        ),
    ),
    DimensionSpec(
        "D6",
        "layered_instructions",
        "规则分层与按需披露",
        "Scope instruction layers and load only those needed for the task.",
        (
            r"\b(?:AGENTS\.md|SKILL\.md|progressive disclosure|layered instructions)\b",
            r"\bload skills? on demand\b",
            r"规则分层|按需(?:加载|披露)|分层指令",
        ),
    ),
    DimensionSpec(
        "D7",
        "output_control",
        "输出契约与停止条件",
        "Specify final response shape, verbosity, or completion conditions.",
        (
            r"\b(?:structured outputs?|"
            r"output (?:schema|format|contracts?)|return (?:valid )?JSON)\b",
            r"\b(?:stop(?:ping)? (?:conditions?|criteria)|done criteria|completion criteria)\b",
            r"输出(?:格式|契约|结构|长度)|停止条件|完成标准",
        ),
    ),
    DimensionSpec(
        "D8",
        "guardrails_feedback",
        "护栏与确定性反馈",
        "Enforce boundaries and check results using reproducible feedback.",
        (
            r"\b(?:guardrails?|deterministic (?:feedback|checks?|validation))\b",
            r"\b(?:lint(?:ing)?|type[- ]?check(?:ing)?|unit tests?)\b",
            r"\b(?:prompt injection|allowlists?|hallucination checks?)\b",
            r"护栏|确定性(?:反馈|校验)|类型检查|单元测试|权限白名单",
        ),
    ),
)

_BY_DIMENSION = {spec.dimension: spec for spec in DIMENSIONS}
_BY_CODE = {spec.code: spec for spec in DIMENSIONS}


def get_dimension(dimension: TechniqueDimension) -> DimensionSpec:
    return _BY_DIMENSION[dimension]


def get_dimension_by_code(code: str) -> DimensionSpec:
    return _BY_CODE[code]
