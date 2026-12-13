"""Offline contracts for task-private temporary storage."""

import json
from pathlib import Path

from playbook.config import Settings
from playbook.eval.runners import _codex_args


def test_explicit_temporary_permissions(tmp_path: Path) -> None:
    args = _codex_args(Settings(), tmp_path, "fake", False, "medium")
    overrides = [args[i + 1] for i, arg in enumerate(args[:-1]) if arg == "-c"]
    filesystem = next(x for x in overrides if x.startswith("permissions.playbook_eval.filesystem="))
    assert '":slash_tmp"="read"' in filesystem
    assert '"/private/var/tmp"="read"' in filesystem
    assert '":tmpdir"="write"' in filesystem
    assert "sandbox_workspace_write.exclude_tmpdir_env_var=true" in overrides
    assert "sandbox_workspace_write.exclude_slash_tmp=true" in overrides
    assert "permissions.playbook_eval.network.enabled=false" in overrides
    assert json.loads(json.dumps(args)) == args


def test_legacy_delegate_approval_is_scoped(tmp_path: Path) -> None:
    args = _codex_args(Settings(), tmp_path, "fake", False, "medium", delegate=True)
    assert 'mcp_servers.playbook_delegate.tools.delegate.approval_mode="approve"' in args
    assert 'approval_policy="never"' in args
    assert "permissions.playbook_eval.network.enabled=false" in args
