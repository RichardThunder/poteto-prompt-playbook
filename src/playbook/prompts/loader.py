"""Validate, snapshot, and render the prompt library."""

import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path

from yaml import YAMLError

from playbook.exceptions import PromptValidationError
from playbook.prompts._files import contained_file, read_yaml
from playbook.prompts.models import LoadedPromptVariant, PromptDiff, PromptVariantManifest

_PLACEHOLDER = re.compile(r"\{\{[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*\}\}|\{\{")
_DEFAULT_VARIABLES = {"task_context": "(No additional workspace context.)"}


def _render(template: str, prefix: str, variables: Mapping[str, str] | None) -> str:
    context = _DEFAULT_VARIABLES | dict(variables or {})

    def substitute(match: re.Match[str]) -> str:
        name = match[1]
        if name is None:
            raise PromptValidationError("invalid placeholder syntax")
        if name not in context:
            raise PromptValidationError(f"unresolved placeholder: {name}")
        return context[name]

    body = _PLACEHOLDER.sub(substitute, template)
    if not prefix:
        return body
    separator = "\n" if prefix.endswith("\n") else "\n\n"
    return prefix + separator + body


def render_prompt(variant: LoadedPromptVariant, variables: Mapping[str, str] | None = None) -> str:
    """Render a snapshotted template. Variables are inserted as literal text in one pass."""
    return _render(variant.template, variant.static_prefix, variables)


def _load_variant(root: Path, path: Path, directory: str) -> LoadedPromptVariant:
    manifest = PromptVariantManifest.model_validate(read_yaml(contained_file(root, path)))
    baseline = directory == "baseline"
    if (manifest.category == "baseline") != baseline or not manifest.id.startswith(
        "baseline_" if baseline else "opt_"
    ):
        raise PromptValidationError(f"ID and category must agree with the {directory}/ directory")

    template_bytes = contained_file(root, path.parent / manifest.template_file).read_bytes()
    prefix_bytes = (
        contained_file(root, path.parent / manifest.static_prefix_file).read_bytes()
        if manifest.static_prefix_file is not None
        else b""
    )
    template, prefix = template_bytes.decode(), prefix_bytes.decode()
    if not template.strip() or (manifest.static_prefix_file is not None and not prefix.strip()):
        raise PromptValidationError("prompt template and configured prefix must be non-blank")
    if _PLACEHOLDER.search(prefix):
        raise PromptValidationError("static prefix cannot contain placeholders")
    system_prompt = _render(template, prefix, None)
    canonical_manifest = json.dumps(
        manifest.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    digest = sha256()
    for payload in (canonical_manifest, template_bytes, prefix_bytes):
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return LoadedPromptVariant(
        manifest=manifest,
        manifest_path=path,
        template=template,
        system_prompt=system_prompt,
        static_prefix=prefix,
        content_sha256=digest.hexdigest(),
        char_count=len(system_prompt),
        estimated_tokens=(len(system_prompt.encode()) + 3) // 4,
    )


def load_all_variants(
    prompts_dir: Path, *, on_invalid: Callable[[Path], None] | None = None
) -> dict[str, LoadedPromptVariant]:
    """Load baseline and optimized YAML files with Markdown paths relative to each manifest."""
    variants: dict[str, LoadedPromptVariant] = {}
    duplicate_ids: set[str] = set()
    try:
        root = prompts_dir.resolve()
        for directory in ("baseline", "optimized"):
            folder = root / directory
            if not folder.resolve().is_relative_to(root):
                raise PromptValidationError(f"{folder}: directory escapes {root}")
            for path in sorted(folder.glob("*.yaml")):
                try:
                    variant = _load_variant(root, path, directory)
                    if variant.manifest.id in variants or variant.manifest.id in duplicate_ids:
                        variants.pop(variant.manifest.id, None)
                        duplicate_ids.add(variant.manifest.id)
                        raise PromptValidationError(f"duplicate variant ID: {variant.manifest.id}")
                    variants[variant.manifest.id] = variant
                except (PromptValidationError, OSError, RuntimeError, ValueError, YAMLError) as exc:
                    if on_invalid is None:
                        raise PromptValidationError(f"{path}: {exc}") from exc
                    on_invalid(path)
    except (OSError, RuntimeError, ValueError) as exc:
        raise PromptValidationError(f"{prompts_dir}: {exc}") from exc
    if not variants and on_invalid is None:
        raise PromptValidationError(f"{prompts_dir}: no prompt variants found")
    return variants


def validate_ingested_evidence(
    variants: Mapping[str, LoadedPromptVariant], db_path: Path, *, handle: str = "poteto"
) -> None:
    """Verify read-only archive provenance through original posts by the target handle."""
    references = [
        (variant.manifest.id, ref)
        for variant in variants.values()
        for ref in variant.manifest.evidence_refs
        if ref.source_kind != "taxonomy_principle"
    ]
    if not references:
        return
    try:
        with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            for variant_id, ref in references:
                if ref.source_kind == "ingested_tweet":
                    sql = """
                        SELECT 1 FROM posts
                        WHERE tweet_id = ? AND handle = ? COLLATE NOCASE AND is_repost = 0
                    """
                    ref_id = ref.ref_id
                else:
                    sql = """
                        SELECT 1 FROM links l WHERE l.url_hash = ? AND l.fetch_status = 'ok'
                        AND EXISTS (
                            SELECT 1 FROM post_links pl JOIN posts p USING (tweet_id)
                            WHERE pl.url_hash = l.url_hash AND p.handle = ? COLLATE NOCASE
                              AND p.is_repost = 0
                        )
                    """
                    ref_id = ref.ref_id.lower()
                if conn.execute(sql, (ref_id, handle)).fetchone() is None:
                    raise PromptValidationError(
                        f"{variant_id}: missing archived {ref.source_kind} {ref.ref_id} "
                        f"with original-post provenance for @{handle}"
                    )
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        raise PromptValidationError(f"Cannot verify evidence in {db_path}: {exc}") from exc


def _map_changes(
    before: Mapping[str, str], after: Mapping[str, str]
) -> dict[str, tuple[str | None, str | None]]:
    return {
        key: (before.get(key), after.get(key))
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }


def diff_variants(base: LoadedPromptVariant, target: LoadedPromptVariant) -> PromptDiff:
    """Compare the default renders and declared optimization changes."""
    before, after = base.manifest, target.manifest
    token_delta = target.estimated_tokens - base.estimated_tokens
    return PromptDiff(
        base_id=before.id,
        target_id=after.id,
        char_delta=target.char_count - base.char_count,
        token_delta=token_delta,
        token_delta_pct=100 * token_delta / base.estimated_tokens if base.estimated_tokens else 0.0,
        added_dimensions=[
            item for item in after.target_dimensions if item not in before.target_dimensions
        ],
        added_techniques=[
            item for item in after.applied_techniques if item not in before.applied_techniques
        ],
        reasoning_effort_change=(before.reasoning_effort, after.reasoning_effort)
        if before.reasoning_effort != after.reasoning_effort
        else None,
        tool_description_changes=_map_changes(
            before.tool_descriptions_override, after.tool_descriptions_override
        ),
        layered_skill_changes=_map_changes(before.layered_skills, after.layered_skills),
        unified_diff="\n".join(
            unified_diff(
                base.system_prompt.split("\n"),
                target.system_prompt.split("\n"),
                fromfile=before.id,
                tofile=after.id,
                lineterm="",
            )
        ),
    )
