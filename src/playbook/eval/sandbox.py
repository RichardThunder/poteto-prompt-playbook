"""Workspace materialization and isolated grading commands."""

import json
import os
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import sysconfig
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import TracebackType
from typing import Self
from uuid import uuid4

from playbook.exceptions import SandboxViolationError
from playbook.prompts.datasets import BenchmarkTask


def sandbox_path(root: Path, relative: str) -> Path:
    """Resolve a relative path within a workspace."""
    path = root / relative
    try:
        if (
            not relative
            or Path(relative).is_absolute()
            or ".." in Path(relative).parts
            or not path.resolve().is_relative_to(root)
        ):
            raise SandboxViolationError("Path escapes the sandbox.")
    except (OSError, RuntimeError, ValueError) as exc:
        raise SandboxViolationError("Invalid sandbox path.") from exc
    return path


MAX_COMMAND_OUTPUT_BYTES = 1_048_576
MAX_SNAPSHOT_FILE_BYTES = 1_048_576
MAX_SNAPSHOT_TOTAL_BYTES = 8_388_608
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _relative_parts(relative: str, *, allow_dir_suffix: bool = True) -> tuple[str, ...]:
    if not allow_dir_suffix and (relative.endswith("/") or relative.endswith("/.")):
        raise SandboxViolationError("Regular file path cannot end with a directory suffix.")
    path = Path(relative)
    if not relative or path.is_absolute() or ".." in path.parts or "\x00" in relative:
        raise SandboxViolationError("Invalid sandbox path.")
    return path.parts


@contextmanager
def _directory_fd(root: Path, parts: tuple[str, ...], *, create: bool = False) -> Iterator[int]:
    parent = os.open(root, _DIRECTORY_FLAGS)
    try:
        for name in parts:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(name, dir_fd=parent)
            child = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
            os.close(parent)
            parent = child
        yield parent
    finally:
        os.close(parent)


def _require_regular(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SandboxViolationError("Only regular, unlinked workspace files are allowed.")


def list_sandbox_dir(root: Path, relative: str) -> list[str]:
    """List a directory pinned by descriptor without following links."""
    with _directory_fd(root, _relative_parts(relative)) as parent:
        return sorted(os.listdir(parent))


def write_sandbox_file(root: Path, relative: str, content: bytes) -> None:
    """Atomically replace a regular file within a pinned directory."""
    parts = _relative_parts(relative, allow_dir_suffix=False)
    if not parts:
        raise SandboxViolationError("Path must reference a file inside the sandbox.")
    with _directory_fd(root, parts[:-1], create=True) as parent:
        name = parts[-1]
        try:
            mode = os.lstat(name, dir_fd=parent)
        except FileNotFoundError:
            pass
        else:
            _require_regular(mode)
        tmp_name = f".playbook-{uuid4().hex}.tmp"
        fd = os.open(
            tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
            os.replace(tmp_name, name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(tmp_name, dir_fd=parent)


class SandboxFileLimitError(SandboxViolationError):
    """A sandbox file exceeds the reader's byte limit."""


def read_sandbox_file(root: Path, relative: str, *, max_file_bytes: int | None = None) -> bytes:
    """Read bounded bytes without following links in any path component."""
    parts = _relative_parts(relative, allow_dir_suffix=False)
    if not parts:
        raise SandboxViolationError("Path must reference a regular file inside the sandbox.")
    cap = MAX_SNAPSHOT_FILE_BYTES if max_file_bytes is None else max_file_bytes
    with _directory_fd(root, parts[:-1]) as parent:
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            _require_regular(info)
            if info.st_size > cap:
                raise SandboxFileLimitError("Workspace file byte limit exceeded.")
            content = stream.read(cap + 1)
            if len(content) > cap:
                raise SandboxFileLimitError("Workspace file byte limit exceeded.")
            return content


def _materialize(root: Path, files: Mapping[str, bytes]) -> None:
    for name, content in files.items():
        path = sandbox_path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


class WorkspaceSnapshot(dict[str, bytes]):
    """Regular workspace file bytes paired with tracked relative directory paths."""

    def __init__(
        self,
        files: Mapping[str, bytes] | None = None,
        *,
        directories: Collection[str] = (),
    ) -> None:
        super().__init__(files or {})
        self.directories: frozenset[str] = frozenset(directories)


class TaskSandbox:
    """A fresh workspace whose snapshots track regular files and directory membership."""

    def __init__(self, task: BenchmarkTask) -> None:
        initial_map = {item.path: item.content.encode() for item in task.sandbox_files}
        initial_dirs = {
            parent.as_posix()
            for path in initial_map
            for parent in Path(path).parents
            if parent != Path(".")
        }
        self.initial_files: WorkspaceSnapshot = WorkspaceSnapshot(
            initial_map, directories=initial_dirs
        )
        self.harness_injected_paths: set[str] = set()
        self._directory: TemporaryDirectory[str]
        self.root: Path

    def __enter__(self) -> Self:
        self._directory = TemporaryDirectory(prefix="playbook-eval-")
        self.root = Path(self._directory.name).resolve()
        try:
            _materialize(self.root, self.initial_files)
        except BaseException:
            self._directory.cleanup()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._directory.cleanup()

    def snapshot_final_files(
        self,
        exclude_paths: Collection[str] = (),
        *,
        max_file_bytes: int | None = None,
        max_total_bytes: int | None = None,
    ) -> WorkspaceSnapshot:
        """Reject symbolic links and special files before reading workspace bytes."""
        files: dict[str, bytes] = {}
        directories: set[str] = set()
        cap = MAX_SNAPSHOT_FILE_BYTES if max_file_bytes is None else max_file_bytes
        remaining = MAX_SNAPSHOT_TOTAL_BYTES if max_total_bytes is None else max_total_bytes
        for path in self.root.rglob("*"):
            info = path.lstat()
            mode = info.st_mode
            if stat.S_ISLNK(mode):
                raise SandboxViolationError("Symbolic links are forbidden in a final workspace.")
            relative = path.relative_to(self.root).as_posix()
            if stat.S_ISDIR(mode):
                if relative not in exclude_paths:
                    directories.add(relative)
                continue
            _require_regular(info)
            if relative not in exclude_paths:
                if info.st_size > remaining:
                    raise SandboxViolationError("Workspace snapshot byte limit exceeded.")
                files[relative] = read_sandbox_file(
                    self.root, relative, max_file_bytes=min(cap, remaining)
                )
                remaining -= len(files[relative])
        return WorkspaceSnapshot(files, directories=directories)


def _python_runtime_candidates() -> tuple[Path, ...]:
    return (
        Path(sys.base_prefix),
        Path(sys.prefix),
        Path(sys.executable).parent,
        Path(sys.executable).resolve().parent,
        Path(sysconfig.get_path("purelib")),
        Path(sysconfig.get_path("platlib")),
    )


def python_runtime_paths() -> set[Path]:
    """Return read-only roots for the verifier interpreter and dependencies."""
    return {
        path
        for item in _python_runtime_candidates()
        if (path := item.resolve()).is_dir() and path != path.parent
    }


def _isolated_argv(root: Path, argv: list[str]) -> list[str]:
    if sys.platform == "darwin" and (launcher := shutil.which("sandbox-exec")):
        system = (
            "/System",
            "/usr/lib",
            "/usr/share",
            "/usr/bin",
            "/bin",
            "/dev",
            "/private/var/db/dyld",
        )
        read_paths = (*system, *(str(path) for path in sorted(python_runtime_paths())), str(root))
        reads = " ".join(f"(subpath {json.dumps(path)})" for path in read_paths)
        profile = (
            "(version 1) (deny default) (allow process*) (allow sysctl-read) "
            "(allow mach-lookup) (allow file-read-metadata) "
            f'(allow file-read* (literal "/") {reads} '
            f"(literal {json.dumps(str(Path(sys.prefix) / 'pyvenv.cfg'))}) "
            f"(literal {json.dumps(sys.executable)})) "
            f'(allow file-write* (subpath {json.dumps(str(root))}) (literal "/dev/null"))'
        )
        return [launcher, "-p", profile, *argv]
    if sys.platform == "linux" and (launcher := shutil.which("bwrap")):
        args = [launcher, "--unshare-all", "--die-with-parent", "--new-session"]
        system_paths = (Path("/usr"), Path("/bin"), Path("/lib"), Path("/lib64"))
        mounts = {path: path for path in system_paths if path.is_dir()}
        for destination in _python_runtime_candidates():
            source = destination.resolve()
            if source.is_dir() and source != source.parent:
                mounts.setdefault(source, source)
                mounts.setdefault(destination, source)
        for destination, source in sorted(mounts.items(), key=lambda pair: pair[0].parts):
            args.extend(("--ro-bind", str(source), str(destination)))
        return [*args, "--dev", "/dev", "--bind", str(root), str(root), "--chdir", str(root), *argv]
    raise SandboxViolationError("No supported local command sandbox is available.")


def run_sandbox_command(
    root: Path, argv: list[str], timeout_seconds: float
) -> tuple[int, str, str]:
    """Run an argv inside OS-enforced file and network containment."""
    if not argv:
        raise SandboxViolationError("A command must specify an executable.")
    command = list(argv)
    if command[0] in {"python", "python3"}:
        command[0] = sys.executable
    env = {
        "PATH": os.defpath,
        "HOME": str(root),
        "TMPDIR": str(root),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTEST_ADDOPTS": "",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    with subprocess.Popen(
        _isolated_argv(root, command),
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            assert process.stdout and process.stderr
            output = {"stdout": bytearray(), "stderr": bytearray()}
            remaining = MAX_COMMAND_OUTPUT_BYTES
            deadline = monotonic() + timeout_seconds
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ, "stdout")
                selector.register(process.stderr, selectors.EVENT_READ, "stderr")
                while selector.get_map():
                    timeout = deadline - monotonic()
                    if timeout <= 0 or not (ready := selector.select(timeout)):
                        return 124, "", "Sandbox command timed out."
                    for key, _ in ready:
                        chunk = os.read(key.fd, min(65536, remaining + 1))
                        if not chunk:
                            selector.unregister(key.fd)
                            continue
                        remaining -= len(chunk)
                        if remaining < 0:
                            return 125, "", "Sandbox command output truncated at the byte limit."
                        output[key.data].extend(chunk)
            process.wait(timeout=max(0, deadline - monotonic()))
        except subprocess.TimeoutExpired:
            return 124, "", "Sandbox command timed out."
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    return (
        process.returncode,
        output["stdout"].decode(errors="replace"),
        output["stderr"].decode(errors="replace"),
    )


def run_verifier_command(
    task: BenchmarkTask, final_files: Mapping[str, bytes], argv: list[str], timeout_seconds: float
) -> tuple[int, str, str]:
    """Grade from an independent workspace built from regular file bytes."""
    with TemporaryDirectory(prefix="playbook-grade-") as directory:
        root = Path(directory).resolve()
        allowed = {item.path for item in task.sandbox_files}
        snapshot = task.build_verification_snapshot(final_files)
        # Without an edit contract, only declared workspace and verifier files can affect grading.
        if not any(item.kind == "only_paths_modified" for item in task.assertions):
            allowed.update(item.path for item in task.verifier_files)
            snapshot = {name: content for name, content in snapshot.items() if name in allowed}
        _materialize(root, snapshot)
        return run_sandbox_command(root, argv, timeout_seconds)
