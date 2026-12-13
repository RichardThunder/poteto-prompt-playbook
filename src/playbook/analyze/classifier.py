"""Offline relevance scoring using domain, dimension, action, and noise signals."""

import re

from playbook.analyze.models import AnalysisUnit, RelevanceResult
from playbook.analyze.taxonomy import DIMENSIONS, passages
from playbook.storage.models import TechniqueDimension

_DOMAIN = re.compile(
    r"\b(?:LLMs?|language models?|system prompts?|prompt engineering|prompts?|"
    r"(?:AI |coding )agents?|Codex|Claude Code|ChatGPT)\b|大模型|提示词|智能体",
    re.IGNORECASE,
)
_NOISE = re.compile(
    r"^(?:good (?:morning|night)|happy birthday|lol|lmao|thanks|thank you|"
    r"check this out|so cool|早安|晚安|哈哈|谢谢)(?:$|[\s!.\uFF01。])",
    re.IGNORECASE,
)
_ACTION = re.compile(
    r"\b(?:add|allocate|avoid|block|cap|check|choose|compact|compress|define|"
    r"delegate|disable|enforce|fix(?:ed)?|give|group|include|isolate|keep|limit|"
    r"load|move|pass|pin|prefer|put|reduce|reject|replace|require|retry|return|"
    r"reus(?:e|ing)|rewrit(?:e|ing)|run|scope|separate|shorten|skip|split|"
    r"stop|strip|summarize|trim|truncat(?:e|ing)|use|using|validate|verify|"
    r"work(?:s|ed) better)\b|使用|采用|改用|压缩|限制|减少|隔离|校验|验证|按需|避免|"
    r"仅传|只传|加载|固定|复用|保留|输出|重试|精简|停止|拒绝",
    re.IGNORECASE,
)
_GENERIC = {"D7", "D8"}
_URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)


def has_action(text: str) -> bool:
    return bool(_ACTION.search(text))


def without_urls(text: str) -> str:
    return _URL.sub("", text)


def unit_context(unit: AnalysisUnit) -> str:
    return without_urls("\n".join(source for _, _, source in unit.sources())).strip()


class RuleRelevanceFilter:
    def classify(self, unit: AnalysisUnit) -> RelevanceResult:
        # Preserve thread context for classification while ignoring words inside URLs.
        text = unit_context(unit)
        excerpts = [
            passage for _, _, source in unit.sources() for passage in passages(without_urls(source))
        ]
        matches = [
            (
                spec,
                tuple(
                    signal for excerpt in excerpts for signal in spec.signals(excerpt, context=text)
                ),
            )
            for spec in DIMENSIONS
        ]
        domain = _DOMAIN.search(text)
        strong_match = any(signals for spec, signals in matches if spec.code not in _GENERIC)
        dimensions: tuple[TechniqueDimension, ...] = tuple(
            spec.dimension for spec, signals in matches if signals
        )
        signals = tuple(dict.fromkeys(signal for _, group in matches for signal in group))
        action = has_action(text)
        noise = len(text) < 14 or (bool(_NOISE.match(text)) and len(text) < 60)
        score = 0.30 * bool(dimensions) + 0.30 * bool(domain) + 0.25 * strong_match + 0.15 * action
        if noise:
            score = min(score, 0.25)
        return RelevanceResult(
            is_relevant=bool(dimensions) and score >= 0.60,
            score=round(score, 2),
            matched_dimensions=dimensions,
            matched_signals=tuple(dict.fromkeys((*signals, domain.group().casefold())))
            if domain
            else signals,
        )
