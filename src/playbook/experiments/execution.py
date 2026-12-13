"""Serial resumable harness; adapters must own shared M6 process admission."""

import json
import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from playbook.exceptions import EvalError
from playbook.experiments.core import Receipt, Task, digest, grade, materialize

# A production adapter must use the project's global M6 process domain. No subprocess
# launcher or private semaphore is provided here, so this harness cannot bypass it.
type Adapter = Callable[[Task, str, Path], Receipt]


def execute_offline(plan: dict, output: Path, adapter: Adapter) -> dict:
    """Exercise identical scheduling with an explicitly offline injected adapter.

    An exclusive claim survives crashes. An unresolved claim stops recovery, rather
    than rerunning a potentially billed attempt or selecting a better result.
    """
    payload = {k: v for k, v in plan.items() if k != "sha256"}
    if digest(payload) != plan["sha256"]:
        raise EvalError("Frozen plan hash mismatch")
    output.mkdir(parents=True, exist_ok=True)
    marker = output / "plan.json"
    if marker.exists():
        if json.loads(marker.read_text()) != plan:
            raise EvalError("Recovery plan differs")
    else:
        atomic_publish(marker, plan)
    tasks = {t["id"]: Task.model_validate(t) for t in plan["tasks"]}
    counts: Counter[str] = Counter()
    for trial in plan["schedule"]:
        target = output / f"{trial['trial']}.json"
        if target.exists():
            receipt = Receipt.model_validate_json(target.read_text())
            if receipt.trial != trial["trial"] or not receipt.offline:
                raise EvalError("Receipt identity or mode mismatch")
            counts[receipt.status] += 1
            continue
        claim = output / f"{trial['trial']}.claim"
        if claim.exists():
            raise EvalError("Unresolved attempt; reconcile before recovery")
        atomic_publish(claim, trial)
        task = tasks[trial["task"]]
        with TemporaryDirectory(prefix="m6-offline-") as directory:
            root = Path(directory)
            materialize(task, root, plan["skills"])
            # Adapter receives a visible-only task: expectations remain in host closure.
            visible = task.model_copy(
                update={"expected": {}, "hidden_verifier": None, "metadata": {}}
            )
            receipt = adapter(visible, plan["prompts"][trial["variant"]], root)
            if not receipt.offline:
                raise EvalError("Offline harness refuses real execution receipts")
            status = receipt.status
            if status in {"success", "task_failure"}:
                status = "success" if grade(task, root) else "task_failure"
            receipt = receipt.model_copy(
                update={
                    "trial": trial["trial"],
                    "task": task.id,
                    "family": task.family,
                    "category": task.category,
                    "variant": trial["variant"],
                    "repeat": trial["repeat"],
                    "status": status,
                }
            )
        atomic_publish(target, receipt.model_dump())
        counts[receipt.status] += 1
        if receipt.status in {"rate_limited", "approval_denied"}:
            break
    return {
        "planned": len(plan["schedule"]),
        "receipted": sum(counts.values()),
        "statuses": dict(counts),
        "offline": True,
    }


def atomic_publish(path: Path, value: object) -> None:
    """Publish complete fsynced JSON without replacing an existing record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
