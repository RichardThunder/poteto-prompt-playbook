"""Ground extracted quotes in archived source text and identify techniques deterministically."""

import json
import re
import unicodedata
from hashlib import sha256

from playbook.analyze.models import AnalysisUnit, ExtractedTechniqueDraft
from playbook.analyze.taxonomy import (
    has_following_qualifier,
    rule_preserves_qualifiers,
)
from playbook.exceptions import AnalysisError
from playbook.storage.models import TechniqueRecord


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def ground_technique(draft: ExtractedTechniqueDraft, unit: AnalysisUnit) -> TechniqueRecord:
    cited_texts = []
    if draft.evidence_tweet_id is not None:
        post = next((p for p in unit.posts if p.tweet_id == draft.evidence_tweet_id), None)
        if post is None:
            raise AnalysisError("Technique cites a post outside the analyzed unit.")
        cited_texts.append(post.text)
    if draft.evidence_url_hash is not None:
        link = next((item for item in unit.links if item.url_hash == draft.evidence_url_hash), None)
        if link is None:
            raise AnalysisError("Technique cites a link outside the analyzed unit.")
        cited_texts.append(link.content_markdown or "")

    # Recover the original span, including whitespace, after a normalized match.
    pattern = r"\s+".join(re.escape(word) for word in draft.evidence_quote.split())
    matched_end = -1
    matched_text = ""
    for text in cited_texts if pattern else ():
        exact_index = text.find(draft.evidence_quote)
        if exact_index >= 0:
            quote = draft.evidence_quote
            matched_text = text
            matched_end = exact_index + len(quote)
            break
        if match := re.search(pattern, text):
            quote = match.group()
            matched_text = text
            matched_end = match.end()
            break
    else:
        raise AnalysisError("Technique quote is missing from its cited evidence.")
    if has_following_qualifier(matched_text, matched_end):
        raise AnalysisError("Technique quote omits an adjacent qualifying condition or exception.")
    if not rule_preserves_qualifiers(quote, draft.actionable_rule):
        raise AnalysisError(
            "Actionable rule omits or alters a qualifying condition or exception from the quote."
        )

    title = normalize_whitespace(unicodedata.normalize("NFKC", draft.title).casefold())
    key = json.dumps([draft.dimension, draft.evidence_tweet_id, draft.evidence_url_hash, title])
    return TechniqueRecord.model_validate(
        {
            **draft.model_dump(),
            "technique_id": sha256(key.encode()).hexdigest()[:32],
            "evidence_quote": quote,
        }
    )
