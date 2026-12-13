"""Incremental analysis orchestration and evidence catalog export."""

import json
from collections import defaultdict
from collections.abc import Iterable, Iterator
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlsplit

import structlog
from pydantic import ValidationError

from playbook.analyze.classifier import RuleRelevanceFilter
from playbook.analyze.evidence import ground_technique
from playbook.analyze.extractor import CodexOAuthExtractor, HeuristicExtractor, TechniqueExtractor
from playbook.analyze.models import (
    AnalysisStateRecord,
    AnalysisUnit,
    AnalyzeMode,
    AnalyzeSummary,
    ExtractedTechniqueDraft,
)
from playbook.analyze.taxonomy import DIMENSIONS
from playbook.config import Settings
from playbook.exceptions import (
    AnalysisError,
    BudgetExceededError,
    RateLimitError,
    SandboxViolationError,
)
from playbook.storage import PlaybookRepository
from playbook.storage.models import PostRecord, TechniqueRecord

_LOG = structlog.get_logger(__name__)
_BATCH_ERRORS = (BudgetExceededError, RateLimitError, SandboxViolationError)

type CatalogEntry = tuple[TechniqueRecord, list[str], list[str]]


def _fingerprint(unit: AnalysisUnit) -> str:
    payload = {
        "analysis_version": 2,
        "posts": [(p.tweet_id, p.handle, p.conversation_id, p.text) for p in unit.posts],
        "links": [
            (link.url_hash, link.content_sha256, link.content_markdown) for link in unit.links
        ],
    }
    return sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


class AnalyzePipeline:
    def __init__(
        self,
        settings: Settings,
        repo: PlaybookRepository,
        mode: AnalyzeMode = AnalyzeMode.HEURISTIC,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.mode = mode
        self.summary = AnalyzeSummary()

    def _units(self, handle: str | None) -> Iterator[AnalysisUnit]:
        threads: dict[tuple[str, str], list[PostRecord]] = defaultdict(list)
        for post in self.repo.list_posts_for_analysis(handle):
            threads[(post.handle.casefold(), post.conversation_id or post.tweet_id)].append(post)
        for posts in threads.values():
            yield AnalysisUnit(source_type="post", posts=tuple(posts))
        for link, _ in self.repo.list_links_for_analysis(handle):
            yield AnalysisUnit(source_type="link", links=(link,))

    def run(self, *, since_last: bool = True, handle: str | None = None) -> AnalyzeSummary:
        handle = handle.removeprefix("@") if handle is not None else None
        self.summary = summary = AnalyzeSummary()
        classifier = RuleRelevanceFilter()
        extractor: TechniqueExtractor = (
            CodexOAuthExtractor(self.settings)
            if self.mode == AnalyzeMode.CODEX_OAUTH
            else HeuristicExtractor()
        )
        for unit in self._units(handle):
            summary.units_scanned += 1
            digest = _fingerprint(unit)
            source_ids = [p.tweet_id for p in unit.posts] + [link.url_hash for link in unit.links]
            if since_last and all(
                (state := self.repo.get_analysis_state(unit.source_type, source_id)) is not None
                and state.status == "ok"
                and state.content_sha256 == digest
                and state.analyzer_mode == self.mode
                for source_id in source_ids
            ):
                summary.skipped += 1
                continue

            relevance = classifier.classify(unit)
            summary.relevant += int(relevance.is_relevant)
            techniques: dict[str, TechniqueRecord] = {}
            error = None
            batch_error = None
            try:
                if relevance.is_relevant:
                    for record in extractor.extract(unit):
                        # The adapter's contract only admits grounded techniques for this unit.
                        techniques.setdefault(record.technique_id, record)
            except (*_BATCH_ERRORS, AnalysisError) as exc:
                error = str(exc)
                if isinstance(exc, _BATCH_ERRORS):
                    batch_error = exc

            summary.usage = extractor.usage
            by_source: dict[str, list[TechniqueRecord]] = defaultdict(list)
            for record in techniques.values():
                owner = record.evidence_url_hash or record.evidence_tweet_id
                if owner is not None:
                    by_source[owner].append(record)

            with self.repo.transaction() as repo:
                for source_id in source_ids:
                    state = AnalysisStateRecord(
                        source_type=unit.source_type,
                        source_id=source_id,
                        content_sha256=digest,
                        analyzer_mode=self.mode,
                        is_relevant=relevance.is_relevant,
                        relevance_score=relevance.score,
                        status="error" if error is not None else "ok",
                        error_message=error,
                    )
                    if error is not None:
                        repo.upsert_analysis_state(state)
                    else:
                        repo.replace_techniques_for_source(
                            unit.source_type, source_id, by_source[source_id], state
                        )
            if error is not None:
                summary.errors += 1
                _LOG.warning(
                    "analysis_unit_failed",
                    source_type=unit.source_type,
                    source_ids=source_ids,
                    error=error,
                    tokens=summary.usage.total,
                )
            else:
                for record in techniques.values():
                    counts = summary.techniques_by_dimension
                    counts[record.dimension] = counts.get(record.dimension, 0) + 1
            if batch_error is not None:
                raise batch_error
        return summary

    def export_catalog(self, path: Path, *, handle: str | None = None) -> None:
        """Export currently grounded catalog entries grouped in taxonomy order."""
        suffix = path.suffix.lower()
        if suffix not in {".md", ".json"}:
            raise AnalysisError("Catalog export path must end in .md or .json.")
        catalog = self._catalog(handle.removeprefix("@") if handle is not None else None)
        if suffix == ".json":
            output = json.dumps(
                [
                    {
                        "code": spec.code,
                        "dimension": spec.dimension,
                        "label": spec.label,
                        "techniques": [
                            {
                                **record.model_dump(),
                                "source_urls": urls,
                                "citing_post_urls": citing_urls,
                            }
                            for record, urls, citing_urls in catalog[spec.dimension]
                        ],
                    }
                    for spec in DIMENSIONS
                ],
                ensure_ascii=False,
                indent=2,
            )
        else:
            lines = ["# Prompt 优化技巧目录", ""]
            for spec in DIMENSIONS:
                lines.extend([f"## {spec.code} {spec.label} (`{spec.dimension}`)", ""])
                for record, urls, citing_urls in catalog[spec.dimension]:
                    lines.extend(
                        [
                            f"### {_markdown_text(record.title)}",
                            "",
                            _markdown_text(record.summary),
                            "",
                            _markdown_text(record.actionable_rule),
                            "",
                            _markdown_links("原始来源", urls),
                            "",
                            *(
                                [_markdown_links("引用贴文", citing_urls), ""]
                                if citing_urls
                                else []
                            ),
                            *(f"    {line}" for line in record.evidence_quote.split("\n")),
                            "",
                        ]
                    )
            output = "\n".join(lines)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output.rstrip() + "\n", encoding="utf-8")

    def _catalog(self, handle: str | None) -> dict[str, list[CatalogEntry]]:
        entries: dict[str, list[CatalogEntry]] = {spec.dimension: [] for spec in DIMENSIONS}
        posts = {post.tweet_id: post for post in self.repo.list_posts_for_analysis(handle)}
        links = {
            link.url_hash: (link, ids) for link, ids in self.repo.list_links_for_analysis(handle)
        }
        for record in self.repo.list_techniques(handle=handle):
            post = posts.get(record.evidence_tweet_id or "")
            link, citing_ids = links.get(record.evidence_url_hash or "", (None, ()))
            unit = AnalysisUnit(
                source_type="link" if link else "post",
                posts=(post,) if post else (),
                links=(link,) if link else (),
            )
            try:
                draft = ExtractedTechniqueDraft.model_validate(
                    record.model_dump(exclude={"technique_id", "created_at"})
                )
                grounded = ground_technique(draft, unit)
            except (AnalysisError, ValidationError):
                continue
            source_urls = _catalog_urls(
                (post.url,) if post else ((link.resolved_url or link.original_url,) if link else ())
            )
            citing_urls = _catalog_urls(
                posts[tweet_id].url for tweet_id in citing_ids if tweet_id in posts
            )
            entries[record.dimension].append(
                (
                    record.model_copy(update={"evidence_quote": grounded.evidence_quote}),
                    source_urls,
                    citing_urls,
                )
            )
        return entries


def _catalog_urls(raw_urls: Iterable[str]) -> list[str]:
    urls = []
    for raw in raw_urls:
        try:
            parts = urlsplit(raw)
        except ValueError:
            continue
        if parts.scheme in {"http", "https"} and parts.hostname:
            urls.append(quote(raw, safe=":/?#[]@!$&'()*+,;=%"))
    return list(dict.fromkeys(urls))


def _markdown_links(label: str, urls: list[str]) -> str:
    return " · ".join(f"[{label} {i}](<{url}>)" for i, url in enumerate(urls, 1))


def _markdown_text(value: str) -> str:
    return "".join(
        "\\" + char if char in r"\`*_{}[]<>()#+-.!|&~" else char for char in " ".join(value.split())
    )
