"""Explicit non-matrix diagnostics using the production B execution path."""

import argparse
from pathlib import Path

from playbook.config import Settings
from playbook.experiments.b_live import execute
from playbook.experiments.core import Task, digest
from playbook.experiments.delegation import freeze
from playbook.experiments.execution import atomic_publish
from playbook.experiments.verifiers import Verification


def prepare(directory: Path) -> list[Path]:
    """Freeze four independent diagnostic plans, never alter matrix prompts."""
    directory.mkdir(parents=True, exist_ok=True)
    task = Task(
        id="diagnostic-sum",
        family="diagnostic-only",
        category="multi_step_tools",
        instruction="Sum the numbers in values.json and write the numeric JSON to result.json.",
        files={"values.json": "[17, 24, 8]", "background.txt": "Unrelated export notes.\n" * 20},
        expected={},
        provenance="Non-matrix diagnostic authored for MCP wiring verification.",
        hidden_verifier=Verification(kind="json", path="result.json", value=49),
        metadata={
            "split": "suitable",
            "necessary_paths": '["values.json"]',
            "worker_instruction": "Sum the supplied numbers and report the sum with evidence.",
        },
    )
    paths = []
    for variant in ("D1", "D2", "D3", "D4"):
        plan = freeze(
            Path("datasets/m6/delegation-development.json"), Path("prompts/m6/delegation")
        )
        plan.pop("sha256")
        plan.update(
            phase="diagnostic",
            tasks=[task.model_dump()],
            schedule=[dict(trial=f"diagnostic-{variant}", task=task.id, variant=variant, repeat=0)],
            prompt=(
                "This is a tool wiring diagnostic, excluded from the experiment. "
                + (
                    "You must call the playbook_delegate delegate MCP tool to read values.json "
                    if variant == "D1"
                    else "You must call the playbook_worker analyze_files MCP tool exactly once "
                    "with paths [\"values.json\"] and instruction 'Sum the numbers'. "
                )
                + "before writing result.json. Then complete the task."
            ),
        )
        path = directory / f"{variant}.json"
        atomic_publish(path, {**plan, "sha256": digest(plan)})
        paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    paths = prepare(args.output)
    for path in paths:
        execute(path, Settings(), args.model, "medium", "low")
        import json

        receipt = json.loads(
            (path.with_suffix(".run") / f"diagnostic-{path.stem}.json").read_text()
        )
        if receipt["tokens"] is None:
            raise ValueError("Unknown diagnostic usage; stop without retry")


if __name__ == "__main__":
    main()
