"""Controlled collaboration v1; independent of historical natural-choice B runs."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from playbook.config import Settings
from playbook.eval.models import TrialUsage
from playbook.eval.runners import TrialInterrupted, run_codex_stream
from playbook.eval.sandbox import read_sandbox_file, write_sandbox_file
from playbook.eval.workers import SharedBudget
from playbook.experiments.b_controlled import policy, workflow
from playbook.experiments.core import Receipt, Task, digest, grade, materialize
from playbook.experiments.delegation import dependency_hashes
from playbook.experiments.execution import atomic_publish
from playbook.experiments.live import configuration


def execute(output: Path, settings: Settings, model: str, effort: str, worker_effort: str) -> None:
    plan = json.loads(output.read_text())
    if plan["phase"] != "controlled-pilot":
        acceptance_path = output.with_suffix(".acceptance.json")
        if not acceptance_path.exists():
            raise ValueError("Development matrix awaits independent acceptance")
        acceptance = json.loads(acceptance_path.read_text())
        if (
            acceptance["schema_version"]
            != (
                "m6-fixed-heldout-acceptance-1"
                if plan["phase"] == "controlled-fixed-heldout-v1"
                else "m6-b-controlled-acceptance-1"
            )
            or acceptance["plan_sha256"] != plan["sha256"]
        ):
            raise ValueError("Development acceptance mismatch")
        for name, expected in acceptance["evidence_sha256"].items():
            if hashlib.sha256(Path(name).read_bytes()).hexdigest() != expected:
                raise ValueError("Acceptance evidence changed")
    if (model, effort, worker_effort) != tuple(plan["model_configuration"]):
        raise ValueError("Frozen model configuration mismatch")
    if digest({k: v for k, v in plan.items() if k != "sha256"}) != plan["sha256"]:
        raise ValueError("Frozen plan mismatch")
    for name, expected in plan["implementation"].items():
        if digest(Path(__file__).with_name(name).read_text()) != expected:
            raise ValueError("Frozen implementation changed")
    if dependency_hashes() != plan["dependencies"]:
        raise ValueError("Frozen runtime dependencies changed")
    efforts = ("none", "minimal", "low", "medium", "high", "xhigh")
    if effort not in efforts or worker_effort not in efforts:
        raise ValueError("Unsupported effort")
    if efforts.index(worker_effort) >= efforts.index(effort):
        raise ValueError("D4 worker effort must be lower than coordinator")
    config = configuration(settings, model, effort)
    config["worker_effort"] = worker_effort
    config["b_dependencies"] = dependency_hashes()
    config["worker_mcp_sha256"] = digest(
        Path(__file__).parents[1].joinpath("eval/worker_mcp.py").read_text()
    )
    directory = output.with_suffix(".run")
    directory.mkdir(exist_ok=True)
    target = directory / "configuration.json"
    if target.exists():
        if json.loads(target.read_text()) != config:
            raise ValueError("Configuration drift")
    else:
        atomic_publish(target, config)
    settings = settings.model_copy(
        update={"openai_model": model, "task_timeout_seconds": 180, "max_turns": 12}
    )
    budget = SharedBudget(settings, model, directory / "ledger.json")
    budget.recover_unknown()
    tasks = {t["id"]: Task.model_validate(t) for t in plan["tasks"]}
    for slot in plan["schedule"]:
        receipt_path = directory / (slot["trial"] + ".json")
        if receipt_path.exists():
            saved = json.loads(receipt_path.read_text())
            if any(saved.get(k) != slot[k] for k in ("trial", "task", "variant", "repeat")):
                raise ValueError("Receipt slot mismatch")
            if saved["tokens"] is None or saved["status"] not in {"success", "task_failure"}:
                raise ValueError("Unreconciled prior result stops spending")
            continue
        identity = slot["trial"]
        atomic_publish(directory / (identity + ".claim"), {**slot, "pid": os.getpid()})
        evidence = directory / (identity + ".evidence")
        evidence.mkdir()
        task = tasks[slot["task"]]
        started = monotonic()
        execution = None
        events: list[dict] = []
        status = "transport_error"
        children: list[dict] = []
        budget.reserve(identity, task.id, settings.max_tokens_per_task, None)
        try:
            with TemporaryDirectory(prefix="m6-b-") as temporary:
                root = Path(temporary)
                materialize(task, root, "All variants have identical workspace/check access.")
                worker_config = None
                if slot["variant"] in {"D2", "D3", "D4"}:
                    snapshot = (evidence / "input-snapshot").resolve()
                    snapshot.mkdir()
                    for name, content in task.files.items():
                        write_sandbox_file(snapshot, name, content.encode())
                    worker_config = evidence / "worker.json"
                    atomic_publish(
                        worker_config,
                        dict(
                            settings=settings.model_dump(mode="json"),
                            ledger=str(budget.ledger.resolve()) if budget.ledger else "",
                            receipts=str((evidence / "children").resolve()),
                            parent_id=identity,
                            task_id=task.id,
                            root=str(root),
                            worker_tokens=settings.max_tokens_per_task,
                            worker_effort=worker_effort if slot["variant"] == "D4" else effort,
                            context_policy=policy(task, slot["variant"]),
                            input_snapshot={"root": str(snapshot), "sha256": digest(task.files)},
                        ),
                    )
                prompt = (
                    plan["prompt"]
                    + "\n"
                    + workflow(task, slot["variant"])
                    + "\n"
                    + json.dumps({"id": task.id, "instruction": task.instruction})
                )
                atomic_publish(evidence / "input.json", {"sha256": digest(prompt)})

                def process(
                    event: str,
                    pid: int,
                    code: int | None,
                    identity: str = identity,
                    events: list[dict] = events,
                ) -> None:
                    budget.process_event(identity, None, event, pid)
                    events.append(dict(event=event, pid=pid, code=code))

                execution = run_codex_stream(
                    settings,
                    root,
                    prompt,
                    model,
                    max_turns=12,
                    effort=effort,
                    observe_usage=lambda u, identity=identity: budget.observe(identity, u),
                    process_event=process,
                    delegate=slot["variant"] == "D1",
                    worker_config=worker_config.resolve() if worker_config else None,
                    isolated_environment=True,
                )
                status = (
                    "success" if execution.status == "ok" and grade(task, root) else "task_failure"
                )
                for name in {*task.files, "result.json"}:
                    source = root / name
                    if source.is_file() and not source.is_symlink():
                        destination = evidence / "artifacts" / name
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(read_sandbox_file(root, name))
        except TrialInterrupted as exc:
            execution = exc.execution
            status = "timeout" if execution.status == "timeout" else "interrupted"
        except (KeyboardInterrupt, Exception) as exc:
            atomic_publish(evidence / "error.json", {"type": type(exc).__name__})
        finally:
            budget.cancel_children(identity)
            for path in (evidence / "children").glob("*.json"):
                if not path.name.endswith((".context.json", ".trace.json", ".rejection.json")):
                    children.append(json.loads(path.read_text()))
            known = (
                status in {"success", "task_failure"}
                and execution is not None
                and execution.status == "ok"
                and all(c["usage"] is not None and c["status"] == "success" for c in children)
            )
            usage = execution.usage if execution is not None else None
            budget.settle(identity, usage, complete=known)
            total = usage if known else None
            if total is not None:
                for child in children:
                    total = total.add(TrialUsage.model_validate(child["usage"]))
            row = {
                "schema_version": "m6-b-controlled-receipt-1",
                **slot,
                "family": task.family,
                "category": task.metadata["split"],
                "status": status,
                "elapsed_seconds": monotonic() - started,
                "tokens": total.total if total else None,
                "input_tokens": total.input_tokens if total else None,
                "output_tokens": total.output_tokens if total else None,
                "cached_input_tokens": total.cached_input_tokens if total else None,
                "children": len(children),
                "analysis_tool_calls": sum(
                    c.tool in {"delegate", "analyze_files"} for c in execution.tool_calls
                )
                if execution
                else 0,
                "overdelegation": bool(children and task.metadata["split"] == "unnecessary"),
                "effort_verified": bool(children)
                and all(
                    c["effort"] == (worker_effort if slot["variant"] == "D4" else effort)
                    for c in children
                ),
            }
            atomic_publish(
                evidence / "trace.json",
                {
                    "execution": execution.model_dump() if execution else None,
                    "events": events,
                },
            )
            row["workflow_compliant"] = compliance(row, children)
            atomic_publish(receipt_path, row)
        if not known or status not in {"success", "task_failure"}:
            break


def as_receipt(row: dict, variant: str) -> Receipt:
    """Statistics adapter only; raw B receipts retain independent schema."""
    return Receipt(
        **{
            k: row[k]
            for k in (
                "trial",
                "task",
                "family",
                "category",
                "repeat",
                "status",
                "input_tokens",
                "output_tokens",
                "cached_input_tokens",
            )
        },
        variant=variant,
    )


def compliance(row: dict, children: list[dict]) -> bool:
    """Process adherence is separate from final artifact correctness."""
    variant = row["variant"]
    if variant == "D0":
        return row["analysis_tool_calls"] == 0 and not children
    if variant == "D1":
        return row["analysis_tool_calls"] == 1 and not children
    return (
        row["analysis_tool_calls"] == 1
        and len(children) == 1
        and children[0]["status"] == "success"
        and children[0]["usage"] is not None
        and bool(children[0]["input_sha256"])
        and row["effort_verified"]
    )
