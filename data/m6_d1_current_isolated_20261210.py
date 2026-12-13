import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from playbook.config import Settings
from playbook.eval.runners import TrialInterrupted, run_codex_stream
from playbook.experiments.execution import atomic_publish
from playbook.experiments.live import configuration

settings = Settings()
usage, processes = [], []
execution, failure = None, None
config = configuration(settings, "gpt-6.2-sol", "medium")
try:
    with TemporaryDirectory(prefix="m6-d1-") as directory:
        root = Path(directory).resolve()
        (root / "note.txt").write_text("Scoped deterministic delegate probe")
        execution = run_codex_stream(
            settings,
            root,
            "Call the playbook_delegate delegate MCP tool exactly once with task='read note', "
            "access='read_only', paths=['note.txt']. Report the returned text. "
            "Do not use shell to read it.",
            "gpt-6.2-sol",
            max_turns=12,
            observe_usage=usage.append,
            effort="medium",
            delegate=True,
            isolated_environment=True,
            process_event=lambda event, pid, code: processes.append(
                dict(event=event, pid=pid, code=code)
            ),
        )
except TrialInterrupted as exc:
    execution, failure = exc.execution, type(exc.reason).__name__
except BaseException as exc:
    failure = type(exc).__name__
finally:
    atomic_publish(
        Path("data/m6-d1-current-isolated-20261210.json"),
        {
            "configuration": config,
            "delegate_sha256": hashlib.sha256(
                Path("src/playbook/eval/delegate_mcp.py").read_bytes()
            ).hexdigest(),
            "failure": failure,
            "execution": execution.model_dump() if execution else None,
            "observed_usage": [u.model_dump() for u in usage],
            "processes": processes,
        },
    )
