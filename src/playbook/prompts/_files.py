"""Path and YAML handling shared by prompt and benchmark loaders."""

from pathlib import Path, PureWindowsPath

import yaml

from playbook.exceptions import PromptValidationError


def relative_path(value: str) -> str:
    if (
        any(part in {"", ".", ".."} for part in value.split("/"))
        or "\\" in value
        or any(ord(char) < 32 for char in value)
        or PureWindowsPath(value).drive
    ):
        raise ValueError("expected a clean relative POSIX path")
    return value


def contained_file(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise PromptValidationError(f"{path}: expected a file inside {root}")
    return resolved


def read_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))
