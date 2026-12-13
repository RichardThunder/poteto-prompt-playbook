"""Offline preparation of full fixed-task evaluation; no population certification."""

import argparse
import hashlib
import json
import random
import runpy
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from playbook.experiments import b_controlled
from playbook.experiments.core import digest, freeze, grade, load_tasks, materialize
from playbook.experiments.delegation import VARIANTS
from playbook.experiments.execution import atomic_publish

BLOCK = {
    "status": "blocked",
    "reason": "Curated families lack a population sampling design; V4 tails are not certified",
}


def audit(root: Path, dataset: str, reference: str, development: str) -> dict:
    """Execute every private reference and negative control in isolated grading sandboxes."""
    tasks = load_tasks(root / dataset)
    dev = load_tasks(root / development)
    solve = runpy.run_path(str(root / reference))["solve"]
    rows = []
    for task in tasks:
        with TemporaryDirectory(prefix="m6-freeze-audit-") as directory:
            folder = Path(directory)
            materialize(task, folder, "")
            initial = grade(task, folder)
            answer = solve(task if dataset.endswith("/formal.json") else task.model_dump())
            assert task.hidden_verifier is not None
            path = folder / task.hidden_verifier.path
            path.write_text(answer if isinstance(answer, str) else json.dumps(answer))
            passed = grade(task, folder)
            path.write_text(
                "{}" if path.suffix == ".json" else "def transform(*args): return None\n"
            )
            negative = grade(task, folder)
            path.unlink()
            missing = grade(task, folder)
            rows.append(
                dict(
                    task=task.id,
                    family=task.family,
                    reference=passed,
                    initial_rejected=not initial,
                    negative_rejected=not negative,
                    missing_rejected=not missing,
                )
            )
    overlap = sorted({t.id for t in tasks} & {t.id for t in dev})
    return {
        "tasks": len(tasks),
        "families": len({t.family for t in tasks}),
        "categories": dict(Counter(t.category for t in tasks)),
        "family_incidence": {
            f: [t.id for t in tasks if t.family == f] for f in sorted({t.family for t in tasks})
        },
        "development_id_overlap": overlap,
        "development_exact_instruction_overlap": [
            t.id for t in tasks if t.instruction in {d.instruction for d in dev}
        ],
        "development_exact_file_bundle_overlap": [
            t.id for t in tasks if digest(t.files) in {digest(d.files) for d in dev}
        ],
        "development_family_overlap": sorted({t.family for t in tasks} & {t.family for t in dev}),
        "visible_whitelist": ["id", "instruction", "files", "rendered public prompt", "skills"],
        "private_fields": ["expected", "hidden_verifier", "reference", "metadata"],
        "semantic_checks": rows,
        "machine_acceptance": not overlap
        and all(
            all(
                r[k]
                for k in ("reference", "initial_rejected", "negative_rejected", "missing_rejected")
            )
            for r in rows
        ),
        "fixed_holdout_suitability": "Suitable for fixed-task description; shared templates",
        "independent_samples": False,
    }


def prepare(root: Path, model: str) -> dict:
    """Freeze all slots, source hashes and inference boundaries without spending."""
    a = freeze(
        load_tasks(root / "datasets/m6/formal.json"), root / "prompts/m6", formal=True, seed=6
    )
    b = b_controlled.freeze(
        root / "datasets/m6/delegation-formal.json",
        root / "prompts/m6/controlled-v1",
        model,
        "controlled-fixed-heldout-v1",
    )
    tasks = load_tasks(root / "datasets/m6/delegation-formal.json")
    rng = random.Random(601)
    blocks = [(t.id, r) for t in tasks for r in range(3)]
    rng.shuffle(blocks)
    schedule = []
    for task, repeat in blocks:
        variants = list(VARIANTS)
        rng.shuffle(variants)
        schedule.extend(
            dict(
                trial=f"controlled-fixed-heldout-v1-{task}-{repeat}-{v}",
                task=task,
                repeat=repeat,
                variant=v,
            )
            for v in variants
        )
    b.update(
        tasks=[t.model_dump() for t in tasks],
        schedule=schedule,
        dataset_status="Full fixed heldout candidate; controlled workflow, not natural delegation",
    )
    b["sha256"] = digest({k: v for k, v in b.items() if k != "sha256"})
    audits = {
        "A": audit(
            root,
            "datasets/m6/formal.json",
            "datasets/m6/formal_reference.py",
            "datasets/m6/development.json",
        ),
        "B": audit(
            root,
            "datasets/m6/delegation-formal.json",
            "datasets/m6/delegation-formal-reference.py",
            "datasets/m6/delegation-development.json",
        ),
    }
    paths = [
        *root.glob("src/playbook/experiments/*.py"),
        *root.glob("src/playbook/eval/*.py"),
        *root.glob("datasets/m6/*"),
        *root.glob("prompts/m6/**/*.md"),
    ]
    hashes = {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
        if p.is_file()
    }
    return dict(
        schema_version="m6-fixed-heldout-preparation-1",
        model=model,
        effort="medium",
        plans={"A": a, "B": b},
        audit=audits,
        source_sha256=hashes,
        population_confirmation=BLOCK,
        dual_benefit=BLOCK,
        noninferiority=BLOCK,
        original_confirmatory_goal_completed=False,
        task_set_evaluation="prepared; independent review required before execution",
        comparisons={"A": [[v, "B"] for v in a["prompts"] if v != "B"], "B": b["comparisons"]},
        thresholds=dict(accuracy_gain=0.05, resource_ratio=0.90, ni_margin=0.02),
        denominator="Every frozen slot; failures remain failures; not_run remains missing",
        missing="Accuracy best/worst bounds; unknown usage blocks resource conclusions",
        usage="Parent plus all child attempts; cached input separately; unknown never zero",
        estimand="Equal category weights, equal tasks within category, three paired repeats",
        permission_applicability="Pending exact configuration and current source hash verification",
        resume="Exclusive receipts; reconcile orphan claims; no selective reruns",
    )


def describe(plan: dict, directory: Path, comparisons: list[list[str]]) -> dict:
    """Describe fixed slots with missing bounds; never emit a population success."""
    tasks = {t["id"]: t for t in plan["tasks"]}
    counts = Counter(t["category"] for t in tasks.values())
    rows = {}
    for slot in plan["schedule"]:
        path = directory / (slot["trial"] + ".json")
        row = json.loads(path.read_text()) if path.exists() else {**slot, "status": "not_run"}
        if any(row.get(k) != slot[k] for k in ("trial", "task", "repeat", "variant")):
            raise ValueError("Receipt identity mismatch")
        rows[(slot["task"], slot["repeat"], slot["variant"])] = row
    effects = []
    for treatment, reference in comparisons:
        low = high = 0.0
        resources = {treatment: 0.0, reference: 0.0}
        known = True
        for task in tasks.values():
            weight = 1 / len(counts) / counts[task["category"]] / 3
            for repeat in range(3):
                pair = [rows[(task["id"], repeat, v)] for v in (treatment, reference)]
                bounds = [
                    (int(r["status"] == "success"), int(r["status"] in {"success", "not_run"}))
                    for r in pair
                ]
                low += weight * (bounds[0][0] - bounds[1][1])
                high += weight * (bounds[0][1] - bounds[1][0])
                for variant, row in zip((treatment, reference), pair, strict=True):
                    tokens = row.get("tokens")
                    if (
                        tokens is None
                        and row.get("input_tokens") is not None
                        and row.get("output_tokens") is not None
                    ):
                        tokens = row["input_tokens"] + row["output_tokens"]
                    if tokens is None:
                        known = False
                    else:
                        resources[variant] += weight * tokens
        effects.append(
            dict(
                treatment=treatment,
                reference=reference,
                accuracy_difference_bounds=[low, high],
                resource_ratio=(
                    resources[treatment] / resources[reference]
                    if known and resources[reference] > 0
                    else None
                ),
                population_decision=BLOCK,
            )
        )
    return dict(
        planned=len(rows),
        statuses=dict(Counter(r["status"] for r in rows.values())),
        paired_descriptive_effects=effects,
        population_confirmation=BLOCK,
    )


def launch(directory: Path, track: str, review_path: Path, proof_path: Path) -> None:
    """Run only after explicit independent review and exact permission configuration match."""
    from playbook.config import Settings
    from playbook.experiments.b_controlled_live import execute
    from playbook.experiments.live import configuration, run_live

    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    review = json.loads(review_path.read_text())
    if (
        review.get("schema_version") != "m6-fixed-heldout-review-1"
        or review.get("manifest_sha256") != hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        or review.get("approved_fixed_task_execution") is not True
        or review.get("population_confirmation") != "blocked"
    ):
        raise ValueError("Independent fixed-task review missing or mismatched")
    root = Path.cwd()
    for name, expected in manifest["source_sha256"].items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Frozen source changed: {name}")
    if not all(a["machine_acceptance"] for a in manifest["audit"].values()):
        raise ValueError("Dataset acceptance failed")
    settings = Settings()
    config = configuration(settings, manifest["model"], manifest["effort"])
    proof = json.loads(proof_path.read_text())
    if proof.get("permission_smoke") is not True or proof.get("configuration") != config:
        raise ValueError("Current permission proof not applicable")
    if track == "B":
        d1_path = review.get("d1_permission_evidence")
        if not d1_path:
            raise ValueError("B requires current deterministic delegate permission evidence")
        d1 = json.loads(Path(d1_path).read_text())
        if (
            hashlib.sha256(Path(d1_path).read_bytes()).hexdigest()
            != review.get("d1_permission_sha256")
            or d1.get("configuration") != config
            or d1.get("failure") is not None
            or not d1.get("execution")
            or d1["execution"].get("status") != "ok"
        ):
            raise ValueError("B deterministic delegate permission proof mismatch")
    plan = manifest["plans"][track]
    plan_path = directory / f"{track}-plan.json"
    if json.loads(plan_path.read_text()) != plan:
        raise ValueError("Plan differs from frozen manifest")
    if track == "A":
        run_live(plan, directory / "A.run", settings, config)
    else:
        acceptance = dict(
            schema_version="m6-fixed-heldout-acceptance-1",
            plan_sha256=plan["sha256"],
            evidence_sha256={
                str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (review_path, proof_path, manifest_path)
            },
        )
        target = plan_path.with_suffix(".acceptance.json")
        if target.exists():
            if json.loads(target.read_text()) != acceptance:
                raise ValueError("Acceptance changed")
        else:
            atomic_publish(target, acceptance)
        execute(plan_path, settings, manifest["model"], "medium", "low")


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--model")
    parser.add_argument("--launch", choices=["A", "B"])
    parser.add_argument("--report", choices=["A", "B"])
    parser.add_argument("--review", type=Path)
    parser.add_argument("--permission-proof", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.report:
        manifest = json.loads((args.output / "manifest.json").read_text())
        track = args.report
        directory = args.output / ("A.run" if track == "A" else "B-plan.run")
        print(
            json.dumps(
                describe(manifest["plans"][track], directory, manifest["comparisons"][track]),
                indent=2,
            )
        )
        return
    if args.launch:
        if args.review is None or args.permission_proof is None:
            parser.error("launch requires --review and --permission-proof")
        launch(args.output, args.launch, args.review, args.permission_proof)
        return
    if not args.model:
        parser.error("preparation requires --model")
    result = prepare(args.root.resolve(), args.model)
    args.output.mkdir(parents=True, exist_ok=True)
    atomic_publish(args.output / "manifest.json", result)
    for track, plan in result["plans"].items():
        atomic_publish(args.output / f"{track}-plan.json", plan)


if __name__ == "__main__":
    main()
