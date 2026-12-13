"""B-track frozen development matrix. No real calls without explicit live command."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from playbook.experiments.core import Task, digest, load_tasks
from playbook.experiments.execution import atomic_publish

VARIANTS = ("D0", "D1", "D2", "D3", "D4")
COMPARISONS = (("D1", "D0"), ("D2", "D0"), ("D3", "D2"), ("D4", "D3"))


def dependency_hashes() -> dict[str, str]:
    """Bind the complete Python implementation, including B-only MCP and workers."""
    root = Path(__file__).parents[1]
    return {str(p.relative_to(root)): digest(p.read_text()) for p in sorted(root.rglob("*.py"))}


def policy(task: Task, variant: str) -> dict:
    """Construct solely from visible fields; permissions are invariant."""
    if variant not in VARIANTS:
        raise ValueError("Unknown variant")
    necessary = json.loads(task.metadata["necessary_paths"])
    return {
        "instruction_prefix": task.instruction
        if variant == "D2"
        else task.metadata["worker_instruction"],
        "allowed_paths": sorted(task.files),
        "forced_context_paths": sorted(task.files) if variant == "D2" else necessary,
    }


def freeze(dataset: Path, prompts: Path, seed: int = 6, *, phase: str = "development") -> dict:
    tasks = load_tasks(dataset)
    if phase not in {"development", "formal"}:
        raise ValueError("Unknown phase")
    required = 20 if phase == "development" else 80
    if len(tasks) != required:
        raise ValueError(f"Need {required} tasks")
    if phase == "development" and len({t.family for t in tasks}) != 20:
        raise ValueError("Need twenty independent development families")
    if Counter(t.metadata["split"] for t in tasks) != {
        "suitable": required // 2,
        "unnecessary": required // 2,
    }:
        raise ValueError("Need balanced decomposition strata")
    rng = random.Random(seed)
    blocks = [(t, repeat) for t in tasks for repeat in range(2 if phase == "development" else 3)]
    rng.shuffle(blocks)
    schedule = []
    for task, repeat in blocks:
        order = list(VARIANTS)
        rng.shuffle(order)
        schedule.extend(
            dict(trial=f"{task.id}-{repeat}-{v}", task=task.id, variant=v, repeat=repeat)
            for v in order
        )
    plan = {
        "schema_version": "m6-b-1",
        "phase": phase,
        "review_status": "candidate" if phase == "formal" else "development",
        "family_count": len({t.family for t in tasks}),
        "power_established": False,
        "dependencies": dependency_hashes(),
        "tasks": [t.model_dump() for t in tasks],
        "prompt": (prompts / "base.md").read_text(),
        "schedule": schedule,
        "seed": seed,
        "comparisons": COMPARISONS,
        "limits": dict(concurrency=2, timeout=180, turns=12, children=2, depth=1),
        "budget": "unlimited",
        "implementation": {
            name: digest(Path(__file__).with_name(name).read_text())
            for name in (
                "delegation.py",
                "b_live.py",
                "b_statistics.py",
                "b_compare.py",
                "verifiers.py",
                "core.py",
            )
        },
    }
    return {**plan, "sha256": digest(plan)}


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("command", choices=["dry-run", "preflight", "live", "report"])
    parser.add_argument(
        "--dataset", type=Path, default=Path("datasets/m6/delegation-development.json")
    )
    parser.add_argument("--phase", choices=["development", "formal"], default="development")
    parser.add_argument("--prompts", type=Path, default=Path("prompts/m6/delegation"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="high")
    parser.add_argument("--worker-effort", default="low")
    args = parser.parse_args()
    from playbook.config import Settings
    from playbook.experiments.b_live import execute
    from playbook.experiments.b_statistics import report
    from playbook.experiments.live import preflight

    if args.command == "dry-run":
        plan = freeze(args.dataset, args.prompts, phase=args.phase)
        atomic_publish(args.output, plan)
        print(
            json.dumps(
                {
                    "planned": len(plan["schedule"]),
                    "real_calls": 0,
                    "phase": plan["phase"],
                    "review_status": plan["review_status"],
                    "family_count": plan["family_count"],
                    "power_established": False,
                }
            )
        )
    elif args.command == "preflight":
        print(json.dumps(preflight(Settings(), args.model, args.effort)))
    elif args.command == "live":
        plan = json.loads(args.output.read_text())
        if plan.get("phase") == "formal" or any(
            t.get("metadata", {}).get("review_status") == "candidate" for t in plan["tasks"]
        ):
            raise ValueError("Formal candidates require independent acceptance; live is blocked")
        execute(args.output, Settings(), args.model, args.effort, args.worker_effort)
    else:
        print(json.dumps(report(args.output), indent=2))


if __name__ == "__main__":
    main()
