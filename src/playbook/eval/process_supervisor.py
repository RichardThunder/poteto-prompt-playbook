"""Owned-child supervision and a project-wide, two-process concurrency domain.

A coordinator holds the group gate; its sequential workers use the second slot.
Locks concern process lifetime only, never accounting or unknown charges.
"""

import contextlib
import fcntl
import hashlib
import json
import os
import select
import signal
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import gettempdir
from time import time

DEFAULT_DOMAIN = Path(__file__).resolve().parents[3] / "data" / "m6-state" / "processes"


def endpoint_path(domain: Path, pid: int, group: str = "standalone") -> Path:
    """Keep Unix socket names below the OS path length bound."""
    digest = hashlib.sha256((str(domain.resolve()) + group).encode()).hexdigest()[:20]
    return Path(gettempdir()) / f"m6-{digest}-{pid}.sock"


def launch(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    domain: Path,
    worker: bool,
    group: str = "standalone",
    timeout: float = 180,
) -> tuple[subprocess.Popen[bytes], int, int]:
    """Start a supervisor, returning its control writer and the actual model PID."""
    control_r, control_w = os.pipe()
    ready_r, ready_w = os.pipe()
    try:
        process = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                str(control_r),
                str(ready_w),
                str(domain),
                str(int(worker)),
                json.dumps(args),
                group,
            ],
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=(control_r, ready_w),
            start_new_session=True,
            bufsize=0,
        )
    except BaseException:
        os.close(control_w)
        os.close(ready_r)
        raise
    finally:
        os.close(control_r)
        os.close(ready_w)
    try:
        with os.fdopen(ready_r, "rb") as ready:
            if not select.select([ready], [], [], timeout)[0]:
                raise OSError("Process admission timed out")
            line = ready.readline()
            if not line:
                raise OSError("Supervisor rejected process admission")
            pid = int(line)
    except BaseException:
        os.close(control_w)
        process.wait()
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        raise
    return process, control_w, pid


def _lock(path: Path, control: int, shared: bool = False):
    handle = path.open("a")
    while True:
        try:
            fcntl.flock(handle, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if select.select([control], [], [], 0.05)[0]:
                handle.close()
                raise EOFError from None


def exited(pid: int) -> bool:
    """Observe exit without wait/reap, keeping the owned PID unavailable for reuse."""
    if sys.platform == "darwin":
        # A zombie remains addressable by kqueue until its owning parent reaps it.
        with contextlib.closing(select.kqueue()) as queue:
            event = select.kevent(
                pid,
                filter=select.KQ_FILTER_PROC,
                flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                fflags=select.KQ_NOTE_EXIT,
            )
            try:
                return bool(queue.control([event], 1, 0))
            except ProcessLookupError:
                return True
    return bool(os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT))


def record(domain: Path, pid: int, event: str) -> None:
    """Append process lifetime evidence under a separate atomic journal lock."""
    with (domain / "events.jsonl").open("a") as output:
        fcntl.flock(output, fcntl.LOCK_EX)
        output.write(json.dumps({"pid": pid, "event": event, "time": time()}) + "\n")
        output.flush()


def main() -> None:
    """Keep the direct child unreaped until group cleanup, pinning its PID."""
    control, ready = map(int, sys.argv[1:3])
    domain = Path(sys.argv[3])
    worker = bool(int(sys.argv[4]))
    domain.mkdir(parents=True, exist_ok=True)
    standalone = not worker and sys.argv[6] == "standalone"
    active = domain / "active-group"
    handles = []
    child = None
    endpoint = None
    address = None
    try:
        if not worker:
            handles.append(_lock(domain / "group.lock", control, shared=standalone))
        if standalone:
            while True:
                acquired = False
                for name in ("parent.lock", "worker.lock"):
                    handle = (domain / name).open("a")
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        handles.append(handle)
                        acquired = True
                        break
                    except BlockingIOError:
                        handle.close()
                if acquired:
                    break
                if select.select([control], [], [], 0.05)[0]:
                    return
        else:
            handles.append(_lock(domain / ("worker.lock" if worker else "parent.lock"), control))
        if worker:
            if not active.exists() or active.read_text() != sys.argv[6]:
                return
        elif not standalone:
            active.write_text(sys.argv[6])
        if select.select([control], [], [], 0)[0]:
            return
        child = subprocess.Popen(json.loads(sys.argv[5]), start_new_session=True)
        if worker:
            (domain / "active-worker").write_text(str(child.pid))
        record(domain, child.pid, "started")
        endpoint = socket.socket(socket.AF_UNIX)
        address = endpoint_path(domain, child.pid, sys.argv[6])
        endpoint.bind(str(address))
        endpoint.listen()
        os.write(ready, f"{child.pid}\n".encode())
        os.close(ready)
        ready = -1
        # waitid WNOWAIT observes exit without reaping: PID cannot be reused before killpg.
        while True:
            if select.select([control, endpoint], [], [], 0.02)[0]:
                break
            if exited(child.pid):
                break
        if not worker and not standalone:
            active.unlink(missing_ok=True)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)
        code = child.wait()
        (domain / f"{child.pid}.exit").write_text(str(code))
        record(domain, child.pid, "exited")
        sys.exit(code if code >= 0 else 128 - code)
    except EOFError:
        pass
    finally:
        # Never release admission while our directly owned model is still running.
        if child is not None and child.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        if child is not None and not worker and not standalone:
            active.unlink(missing_ok=True)
            cleanup_lock = (domain / "worker.lock").open("a")
            while True:
                try:
                    fcntl.flock(cleanup_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    with contextlib.suppress(OSError, ValueError):
                        pid = int((domain / "active-worker").read_text())
                        with socket.socket(socket.AF_UNIX) as channel:
                            channel.connect(str(endpoint_path(domain, pid, sys.argv[6])))
                    select.select([], [], [], 0.02)
            handles.append(cleanup_lock)
        if endpoint is not None:
            endpoint.close()
        if address is not None:
            address.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            os.close(ready)
        for handle in handles:
            handle.close()


if __name__ == "__main__":
    main()
