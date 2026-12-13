"""Four preregistered paired contrasts, stratified by decomposition suitability."""

import json
from collections import Counter
from pathlib import Path
from statistics import mean

from playbook.experiments.b_compare import compare
from playbook.experiments.b_live import as_receipt
from playbook.experiments.delegation import COMPARISONS


def report(plan_path: Path) -> dict:
    plan = json.loads(plan_path.read_text())
    directory = plan_path.with_suffix(".run")
    rows = []
    for slot in plan["schedule"]:
        path = directory / (slot["trial"] + ".json")
        rows.append(
            json.loads(path.read_text())
            if path.exists()
            else {**slot, "status": "not_run", "tokens": None}
        )
    complete = all(r["status"] != "not_run" for r in rows)
    comparisons = {}
    if complete:
        for new, base in COMPARISONS:
            adapted = [
                as_receipt(r, "B" if r["variant"] == base else new)
                for r in rows
                if r["variant"] in {new, base}
            ]
            comparisons[new + "-" + base] = compare(adapted, new)
    tasks = {t["id"]: t for t in plan["tasks"]}
    bounds = {}
    for new, base in COMPARISONS:
        lo, hi = [], []
        for category in ("suitable", "unnecessary"):
            group = [r for r in rows if tasks[r["task"]]["metadata"]["split"] == category]
            b = [r for r in group if r["variant"] == base]
            v = [r for r in group if r["variant"] == new]
            faults = {
                "not_run",
                "transport_error",
                "approval_denied",
                "interrupted",
                "rate_limited",
            }
            delta = sum(r["status"] == "success" for r in v) - sum(
                r["status"] == "success" for r in b
            )
            lo.append((delta - sum(r["status"] in faults for r in b)) / len(b))
            hi.append((delta + sum(r["status"] in faults for r in v)) / len(v))
        bounds[new + "-" + base] = [mean(lo), mean(hi)]
    ledger_path = directory / "ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else None
    sensitivity = {}
    faults = {"transport_error", "approval_denied", "interrupted", "rate_limited", "not_run"}
    if complete:
        for new, base in COMPARISONS:
            invalid = {
                (r["task"], r["repeat"])
                for r in rows
                if r["variant"] in {new, base} and r["status"] in faults
            }
            retained = [
                as_receipt(r, "B" if r["variant"] == base else new)
                for r in rows
                if r["variant"] in {new, base} and (r["task"], r["repeat"]) not in invalid
            ]
            sensitivity[new + "-" + base] = {
                "retained": len(retained),
                "comparison": compare(retained, new) if retained else None,
            }
    return {
        "sensitivity": sensitivity,
        "estimated_execution_usd": sum(v[2] for v in ledger["charges"].values())
        if ledger and not ledger["halted"]
        else None,
        "judge_usage": "N/A: deterministic acceptance only",
        "statuses": dict(Counter(r["status"] for r in rows)),
        "missing_accuracy_bounds": bounds,
        "mechanisms": {
            v: {
                "worker_calls": sum(r.get("children", 0) for r in rows if r["variant"] == v),
                "overdelegations": sum(
                    r.get("overdelegation", False) for r in rows if r["variant"] == v
                ),
            }
            for v in plan.get("variants", ["D0", "D1", "D2", "D3", "D4"])
        },
        "schema_version": "m6-b-report-1",
        "planned": len(rows),
        "observed": sum(r["status"] != "not_run" for r in rows),
        "slots": rows,
        "comparisons": comparisons,
        "unknown_usage": sum(r["tokens"] is None for r in rows),
        "interval_correction": "Bonferroni 8 endpoints, family error 0.05",
        "interpretation": "Development only; formal 80 tasks pending.",
    }
