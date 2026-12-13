"""Offline freeze and single-trial rehearsal; no implicit model calls."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playbook.experiments.core import (
    Receipt,
    freeze,
    grade,
    load_tasks,
    materialize,
    save_exclusive,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=["dry-run", "rehearse", "preflight", "live", "resume", "report", "reconcile"],
    )
    parser.add_argument("--tasks", type=Path, default=Path("datasets/m6/development.json"))
    parser.add_argument("--prompts", type=Path, default=Path("prompts/m6"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--formal", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--exec-evidence", type=Path)
    parser.add_argument("--permission-proof", type=Path)
    parser.add_argument("--trial")
    parser.add_argument("--reconciliation", type=Path)
    args = parser.parse_args()
    if args.command == "reconcile":
        from playbook.experiments.live import reconcile

        if not args.trial or not args.reconciliation:
            parser.error("--trial and --reconciliation audit are required")
        reconcile(args.output, args.trial, args.reconciliation)
        return
    if args.command in {"preflight", "live", "resume"}:
        from playbook.config import Settings
        from playbook.experiments.live import configuration, permission_probe, preflight, run_live

        if not args.model:
            parser.error("--model is required for live configuration")
        settings = Settings()
        if args.command == "preflight":
            if args.output.exists():
                parser.error("Preflight output already exists; refusing another probe")
            try:
                proof = preflight(settings, args.model, args.effort)
                if args.exec_evidence:
                    from playbook.experiments.live import sandbox_permission_proof

                    proof = sandbox_permission_proof(
                        settings, proof["configuration"], args.exec_evidence
                    )
                elif args.probe:
                    proof = permission_probe(settings, proof["configuration"])
            except (Exception, KeyboardInterrupt, SystemExit) as exc:
                proof = {
                    "permission_smoke": False,
                    "failure": type(exc).__name__,
                    "usage_known": False,
                    "observed_usage": [],
                    "execution": None,
                }

            save_exclusive(args.output, proof)
            return
        config = configuration(settings, args.model, args.effort)
        if not args.permission_proof:
            parser.error("--permission-proof from preflight --probe is required")
        proof = json.loads(args.permission_proof.read_text())
        if not proof.get("permission_smoke") or proof["configuration"] != config:
            parser.error("Permission proof missing or configuration differs")
        if args.command == "resume":
            plan = json.loads((args.output / "plan.json").read_text())
        else:
            plan = freeze(load_tasks(args.tasks), args.prompts, formal=args.formal, seed=6)
        print(json.dumps(run_live(plan, args.output, settings, config)))
        return
    if args.command == "report":
        from playbook.experiments.statistics import report

        plan = json.loads((args.output / "plan.json").read_text())
        rows = [
            Receipt.model_validate_json(p.read_text())
            for p in args.output.glob("*.json")
            if p.name not in {"plan.json", "configuration.json", "report.json"}
        ]
        result = report(plan, rows)
        config = json.loads((args.output / "configuration.json").read_text())
        rates = config["prices"][config["model"]]
        known = [r for r in rows if r.tokens is not None and r.cached_input_tokens is not None]
        result["observed_cost_usd_estimate"] = sum(
            (
                ((r.input_tokens or 0) - (r.cached_input_tokens or 0)) * rates[0]
                + (r.cached_input_tokens or 0) * rates[1]
                + (r.output_tokens or 0) * rates[2]
            )
            / 1_000_000
            for r in known
        )
        result["cost_complete"] = len(known) == len(plan["schedule"])
        result["price_configuration"] = config["prices"]
        print(json.dumps(result, indent=2))
        return
    tasks = load_tasks(args.tasks)
    plan = freeze(tasks, args.prompts, formal=args.formal, seed=6)
    if args.command == "dry-run":
        save_exclusive(args.output, plan)
        print(json.dumps({"sha256": plan["sha256"], "trials": len(plan["schedule"])}))
        return
    task = tasks[0]
    with TemporaryDirectory(prefix="m6-rehearsal-") as directory:
        root = Path(directory)
        materialize(task, root, plan["skills"])
        # A deliberately failing offline adapter tests failure classification without answers.
        passed = grade(task, root)
    receipt = Receipt(
        trial="offline-rehearsal",
        task=task.id,
        family=task.family,
        category=task.category,
        variant="B",
        repeat=0,
        offline=True,
        status="success" if passed else "task_failure",
    )
    save_exclusive(args.output, receipt.model_dump())
    print(receipt.model_dump_json())


if __name__ == "__main__":
    main()
