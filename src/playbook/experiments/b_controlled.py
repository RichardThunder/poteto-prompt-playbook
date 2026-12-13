"""Freeze and run the independent controlled collaboration mechanism v1."""

import argparse
import hashlib
import json
import random
from pathlib import Path

from playbook.experiments.core import Task, digest, load_tasks
from playbook.experiments.delegation import VARIANTS, dependency_hashes
from playbook.experiments.execution import atomic_publish


def policy(task: Task, variant: str) -> dict:
    """Same read-only instruction and permissions; vary injected files only."""
    return {
        "instruction_prefix": task.metadata["worker_instruction"],
        "allowed_paths": sorted(task.files),
        "forced_context_paths": sorted(task.files)
        if variant == "D2"
        else json.loads(task.metadata["necessary_paths"]),
    }


def workflow(task: Task, variant: str) -> str:
    """Require the preregistered process without revealing hidden expectations."""
    paths = json.loads(task.metadata["necessary_paths"])
    if variant == "D0":
        return "Complete the task yourself using workspace tools."
    if variant == "D1":
        return (
            "Before implementing, call the playbook_delegate delegate MCP tool exactly once "
            f"to read {json.dumps(paths[0])}. Inspect its returned content, then complete the task."
        )
    return (
        "Before implementing, call the playbook_worker analyze_files MCP tool exactly once "
        f"with paths {json.dumps(paths)} and instruction "
        f"{json.dumps(task.metadata['worker_instruction'])}. "
        "Wait for the real worker result, verify its cited evidence against the workspace, "
        "integrate its advice into your implementation, then verify the final deliverable. "
        "If the tool fails or is denied, retain that failure and finish what you can; do not retry."
    )


def freeze(dataset: Path, prompts: Path, model: str, phase: str) -> dict:
    """Small balanced development plan; pilot is a separate one-task coverage gate."""
    tasks = load_tasks(dataset)
    suitable = next(t for t in tasks if t.metadata["split"] == "suitable")
    unnecessary = next(t for t in tasks if t.metadata["split"] == "unnecessary")
    selected = [suitable] if phase == "controlled-pilot" else [suitable, unnecessary]
    schedule = []
    rng = random.Random(601)
    for task in selected:
        order = list(VARIANTS)
        rng.shuffle(order)
        schedule.extend(
            dict(trial=f"{phase}-{task.id}-{v}", task=task.id, variant=v, repeat=0) for v in order
        )
    plan = {
        "schema_version": "m6-b-controlled-plan-1",
        "phase": phase,
        "estimand": "End-to-end effect of executing the assigned collaboration workflow",
        "dataset_status": "Reused development tasks; mechanism development, not holdout",
        "power_established": False,
        "model_configuration": [model, "medium", "low"],
        "tasks": [t.model_dump() for t in selected],
        "prompt": (prompts / "base.md").read_text(),
        "schedule": schedule,
        "dependencies": dependency_hashes(),
        "implementation": {
            name: digest(Path(__file__).with_name(name).read_text())
            for name in ("b_controlled.py", "b_controlled_live.py")
        },
        "limits": dict(concurrency=2, timeout=180, turns=12, children=2, depth=1),
        "budget": "unlimited",
        "comparisons": [["D1", "D0"], ["D2", "D0"], ["D3", "D2"], ["D4", "D3"]],
    }
    return {**plan, "sha256": digest(plan)}


def accept_development(plan_path: Path, pilot: Path, previous: Path) -> dict:
    """Bind reviewed pilot evidence and the original plan to its successor."""
    plan = json.loads(plan_path.read_text())
    old = json.loads(previous.read_text())
    coverage = report(pilot)
    if plan["phase"] != "controlled-development":
        raise ValueError("Development plan required")
    if coverage["planned"] != 5 or coverage["workflow_compliant"] != 5:
        raise ValueError("Pilot acceptance failed")
    for key in ("tasks", "schedule", "model_configuration", "limits", "budget", "prompt"):
        if plan[key] != old[key]:
            raise ValueError(f"Original configuration changed: {key}")
    files = [pilot, previous, *sorted(pilot.with_suffix(".run").rglob("*"))]
    return {
        "schema_version": "m6-b-controlled-acceptance-1",
        "accepted_by": "Astra independent review and explicit execution authorization",
        "plan_sha256": plan["sha256"],
        "evidence_sha256": {
            str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
            if p.is_file()
        },
        "scope": "Two reused development tasks; ten slots; no significance claim",
    }


def report(path: Path) -> dict:
    """Keep every planned slot, including failures and pending slots, in denominators."""
    plan = json.loads(path.read_text())
    directory = path.with_suffix(".run")
    rows = []
    for slot in plan["schedule"]:
        receipt = directory / (slot["trial"] + ".json")
        rows.append(
            json.loads(receipt.read_text()) if receipt.exists() else {**slot, "status": "not_run"}
        )
    return {
        "schema_version": "m6-b-controlled-report-1",
        "phase": plan["phase"],
        "planned": len(rows),
        "success": sum(r["status"] == "success" for r in rows),
        "workflow_compliant": sum(r.get("workflow_compliant", False) for r in rows),
        "slots": rows,
        "benefit_claim": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("command", choices=["freeze", "accept", "live", "report"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--phase",
        choices=["controlled-pilot", "controlled-development"],
        default="controlled-pilot",
    )
    parser.add_argument(
        "--dataset", type=Path, default=Path("datasets/m6/delegation-development.json")
    )
    parser.add_argument("--prompts", type=Path, default=Path("prompts/m6/controlled-v1"))
    parser.add_argument("--pilot", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if args.command == "freeze":
        atomic_publish(args.output, freeze(args.dataset, args.prompts, args.model, args.phase))
    elif args.command == "accept":
        if args.pilot is None or args.previous is None:
            parser.error("accept requires --pilot and --previous")
        atomic_publish(
            args.output.with_suffix(".acceptance.json"),
            accept_development(args.output, args.pilot, args.previous),
        )
    elif args.command == "report":
        print(json.dumps(report(args.output), indent=2))
    else:
        from playbook.config import Settings
        from playbook.experiments.b_controlled_live import execute

        execute(args.output, Settings(), args.model, "medium", "low")


if __name__ == "__main__":
    main()
