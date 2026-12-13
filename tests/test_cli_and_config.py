"""Offline CLI and configuration unit tests."""

from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from playbook.cli import app
from playbook.config import Settings

runner = CliRunner()


def test_settings_loads_env_prefix(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("PLAYBOOK_INGEST_HANDLE", "poteto_test")
    monkeypatch.setenv("PLAYBOOK_MAX_RUN_TOKENS", "12345")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.ingest_handle == "poteto_test"
    assert settings.max_run_tokens == 12345
    assert settings.llm_provider == "codex-oauth"


def test_cli_version_and_init_db(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"

    ver_res = runner.invoke(app, ["version"])
    assert ver_res.exit_code == 0
    assert "0.1.0" in ver_res.stdout

    init_res = runner.invoke(app, ["init-db", "--db-path", str(db_file)])
    assert init_res.exit_code == 0
    assert db_file.exists()
    assert "applied migrations: [1, 2, 3]" in " ".join(init_res.stdout.split())
