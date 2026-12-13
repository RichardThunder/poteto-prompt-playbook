"""Offline snapshot reads and validation."""

import json
from pathlib import Path

import structlog
from pydantic import ValidationError

from playbook.exceptions import IngestError
from playbook.ingest.models import RawTweet, Snapshot


def load_snapshot(path: Path, handle: str) -> Snapshot:
    """Validate the envelope and isolate malformed individual posts."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            payload = {"posts": payload}
        if not isinstance(payload, dict) or not isinstance(payload.get("posts"), list):
            raise IngestError("Expected a JSON posts array or an object containing a posts array.")
        raw_posts = payload["posts"]
        snapshot = Snapshot.model_validate({**payload, "posts": [], "posts_invalid": 0})
    except (OSError, ValueError) as exc:
        raise IngestError("Cannot read snapshot. Check the path and JSON schema.") from exc

    if snapshot.handle is not None and snapshot.handle.lower() != handle.lower():
        raise IngestError("Snapshot handle does not match --handle.")
    for index, raw in enumerate(raw_posts):
        try:
            snapshot.posts.append(RawTweet.model_validate(raw))
        except ValidationError as exc:
            snapshot.posts_invalid += 1
            structlog.get_logger().warning(
                "invalid_snapshot_post", handle=handle, index=index, errors=exc.error_count()
            )
    if raw_posts and not snapshot.posts:
        raise IngestError("Snapshot contains no valid posts.")
    return snapshot
