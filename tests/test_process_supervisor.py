"""Real local processes exercise locking and EOF cleanup without model traffic."""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playbook.eval.process_supervisor import launch


def test_independent_callers_serialize_groups(tmp_path: Path) -> None:
    def run() -> None:
        child, control, _ = launch(
            [sys.executable, "-c", "import time; time.sleep(.15)"],
            cwd=tmp_path,
            env=dict(os.environ),
            domain=tmp_path / "domain",
            worker=False,
        )
        child.wait(timeout=5)
        os.close(control)
        assert child.returncode == 0

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: run(), range(3)))


def test_control_eof_cancels_owned_process(tmp_path: Path) -> None:
    child, control, pid = launch(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=tmp_path,
        env=dict(os.environ),
        domain=tmp_path,
        worker=False,
    )
    os.close(control)
    child.wait(timeout=5)
    assert child.returncode != 0
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("model survived EOF")


def test_host_sigkill_closes_control_and_recovers_domain(tmp_path: Path) -> None:
    import json
    import subprocess

    from playbook.eval.process_supervisor import __file__ as module_file

    host = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys,os,time;sys.path.insert(0,sys.argv[1]);"
            "from playbook.eval.process_supervisor import launch;from pathlib import Path;"
            "p,c,pid=launch([sys.executable,'-c','import time;time.sleep(60)'],"
            "cwd=Path(sys.argv[2]),env=dict(os.environ),domain=Path(sys.argv[2]),worker=False);"
            "Path(sys.argv[2],'ready').write_text(str(pid));time.sleep(60)",
            str(Path(module_file).parents[2]),
            str(tmp_path),
        ]
    )
    from time import monotonic, sleep

    deadline = monotonic() + 5
    while not (tmp_path / "ready").exists() and monotonic() < deadline:
        sleep(0.02)
    assert (tmp_path / "ready").exists()
    host.kill()
    host.wait()
    events = []
    while monotonic() < deadline:
        events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
        if events[-1]["event"] == "exited":
            break
        sleep(0.02)
    assert events[-1]["event"] == "exited"


def test_two_parent_groups_and_creation_window_cancel(tmp_path: Path) -> None:
    import json

    def group(token: str) -> None:
        parent, control, _ = launch(
            [sys.executable, "-c", "import time;time.sleep(.3)"],
            cwd=tmp_path,
            env=dict(os.environ),
            domain=tmp_path,
            worker=False,
            group=token,
        )
        worker, wc, _ = launch(
            [sys.executable, "-c", "import time;time.sleep(.1)"],
            cwd=tmp_path,
            env=dict(os.environ),
            domain=tmp_path,
            worker=True,
            group=token,
        )
        worker.wait(timeout=5)
        os.close(wc)
        os.close(control)
        parent.wait(timeout=5)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(group, ["ledger-a", "ledger-b"]))
    active = set()
    peak = 0
    for line in (tmp_path / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        if event["event"] == "started":
            active.add(event["pid"])
        else:
            active.remove(event["pid"])
        peak = max(peak, len(active))
    assert peak == 2 and not active


def test_journal_failure_after_spawn_reaps_child(tmp_path: Path) -> None:
    import pytest

    # A directory at the journal path forces record() to fail after Popen.
    (tmp_path / "events.jsonl").mkdir()
    with pytest.raises(OSError, match="rejected"):
        launch(
            [sys.executable, "-c", "import time;time.sleep(60)"],
            cwd=tmp_path,
            env=dict(os.environ),
            domain=tmp_path,
            worker=False,
        )
    (tmp_path / "events.jsonl").rmdir()
    process, control, _ = launch(
        [sys.executable, "-c", "pass"],
        cwd=tmp_path,
        env=dict(os.environ),
        domain=tmp_path,
        worker=False,
    )
    process.wait(timeout=5)
    os.close(control)
    assert process.returncode == 0


def test_socket_failure_reaps_before_releasing_slot(tmp_path: Path, monkeypatch) -> None:
    import json
    import socket
    import subprocess

    import pytest

    from playbook.eval import process_supervisor as supervisor

    children = []
    popen = subprocess.Popen

    def spawn(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        return child

    class BrokenSocket(socket.socket):
        def bind(self, address):
            raise OSError("injected bind failure")

    control_r, control_w = os.pipe()
    ready_r, ready_w = os.pipe()
    monkeypatch.setattr(supervisor.subprocess, "Popen", spawn)
    monkeypatch.setattr(supervisor.socket, "socket", BrokenSocket)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "supervisor",
            str(control_r),
            str(ready_w),
            str(tmp_path),
            "0",
            json.dumps([sys.executable, "-c", "import time;time.sleep(60)"]),
            "fault-group",
        ],
    )
    try:
        with pytest.raises(OSError, match="injected"):
            supervisor.main()
        assert len(children) == 1 and children[0].returncode is not None
        with pytest.raises(ProcessLookupError):
            os.kill(children[0].pid, 0)
    finally:
        for fd in (control_r, control_w, ready_r):
            os.close(fd)


def test_cancel_during_worker_admission_rejects_late_child(tmp_path: Path) -> None:
    import fcntl
    from time import sleep

    import pytest

    parent, control, _ = launch(
        [sys.executable, "-c", "import time;time.sleep(60)"],
        cwd=tmp_path,
        env=dict(os.environ),
        domain=tmp_path,
        worker=False,
        group="cancel-window",
    )
    with (tmp_path / "worker.lock").open("a") as hold:
        fcntl.flock(hold, fcntl.LOCK_EX)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                launch,
                [sys.executable, "-c", "import time;time.sleep(60)"],
                cwd=tmp_path,
                env=dict(os.environ),
                domain=tmp_path,
                worker=True,
                group="cancel-window",
            )
            os.close(control)
            deadline = __import__("time").monotonic() + 5
            while (tmp_path / "active-group").exists() and __import__(
                "time"
            ).monotonic() < deadline:
                sleep(0.02)
            assert not (tmp_path / "active-group").exists()
            fcntl.flock(hold, fcntl.LOCK_UN)
            with pytest.raises(OSError, match="rejected"):
                pending.result(timeout=5)
    parent.wait(timeout=5)
