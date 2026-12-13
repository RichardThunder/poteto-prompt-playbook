"""Read-only terminal audit; never reconcile, mutate receipts or launch models."""

import fcntl
import hashlib
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

base = Path("reports/m6-heldout-protocol")
root = base / "A.run"
manifest = json.loads((base / "manifest.json").read_text())
plan = manifest["plans"]["A"]
slots, anomalies, failures = [], [], []
totals = Counter()
for slot in plan["schedule"]:
    path = root / (slot["trial"] + ".json")
    row = {**slot, "status": "not_run"}
    if path.exists():
        row = json.loads(path.read_text())
        evidence = json.loads((root / (slot["trial"] + ".evidence") / "execution.json").read_text())
        execution = evidence["execution"]
        processes = evidence["processes"]
        if any(row[k] != slot[k] for k in ("trial", "task", "variant", "repeat")):
            anomalies.append({"trial": slot["trial"], "issue": "receipt_identity"})
        if (
            execution is None
            or execution["raw_events_truncated"]
            or execution["tool_trace_truncated"]
        ):
            anomalies.append({"trial": slot["trial"], "issue": "missing_or_truncated_trace"})
        if (
            not processes
            or processes[0]["event"] != "started"
            or processes[-1]["event"] != "exited"
        ):
            anomalies.append({"trial": slot["trial"], "issue": "missing_process_exit"})
        if row["input_tokens"] is not None:
            for key in ("input_tokens", "output_tokens", "cached_input_tokens"):
                totals[key] += row[key]
                if execution["usage"][key] != row[key]:
                    anomalies.append(
                        {"trial": slot["trial"], "issue": "usage_mismatch", "field": key}
                    )
        if row["status"] != "success":
            failures.append(
                {
                    "receipt": str(path),
                    "row": row,
                    "processes": processes,
                    "observed_usage": evidence["observed_usage"],
                    "raw_usage_events": [
                        event for event in execution["raw_events"] if "usage" in event
                    ],
                    "last_raw_events": execution["raw_events"][-3:],
                }
            )
    slots.append(row)
domain = Path("data/m6-state/processes")
locks = {}
for name in ("parent.lock", "worker.lock", "group.lock"):
    with (domain / name).open("rb") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locks[name] = "available"
            fcntl.flock(handle, fcntl.LOCK_UN)
        except BlockingIOError:
            locks[name] = "held"
process_snapshot = subprocess.run(
    ["ps", "-axo", "pid,ppid,stat,command"], capture_output=True, text=True, check=True, timeout=10
).stdout
live_processes = [
    line
    for line in process_snapshot.splitlines()[1:]
    if ("process_supervisor.py" in line or "playbook.experiments.formal_run --launch A" in line)
    and int(line.split()[0]) not in (os.getpid(), os.getppid())
]
claims = list(root.glob("*.claim"))
orphan_claims = [str(p) for p in claims if not p.with_suffix(".json").exists()]
source_drift = [
    name
    for name, expected in manifest["source_sha256"].items()
    if hashlib.sha256(Path(name).read_bytes()).hexdigest() != expected
]
file_hashes = {
    str(p): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in sorted(root.rglob("*"))
    if p.is_file()
}
statuses = dict(Counter(row["status"] for row in slots))
result = {
    "schema_version": "m6-a-terminal-audit-1",
    "state": "partial/stopped",
    "main_command_exit": 0,
    "planned": len(slots),
    "statuses": statuses,
    "known_usage_subtotal": dict(totals),
    "unknown_usage_trials": [
        r["trial"] for r in slots if r["status"] != "not_run" and r.get("input_tokens") is None
    ],
    "resource_conclusion": "blocked: unknown timeout usage and unrun slots",
    "child_model_calls": 0,
    "judge_model_calls": 0,
    "population_confirmation": "blocked",
    "slots": slots,
    "failures": failures,
    "claims": len(claims),
    "orphan_claims": orphan_claims,
    "anomalies": anomalies,
    "source_drift": source_drift,
    "default_domain": {
        "path": str(domain),
        "locks": locks,
        "active_group_exists": (domain / "active-group").exists(),
        "live_model_or_supervisor_processes": live_processes,
        "stale_active_worker_marker": (domain / "active-worker").read_text(),
        "timeout_pid_exit_record": (domain / "4329.exit").read_text(),
    },
    "file_sha256": file_hashes,
}
Path("data/m6-a-heldout-terminal-audit-20261210.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n"
)
print(
    json.dumps(
        {
            k: result[k]
            for k in (
                "state",
                "planned",
                "statuses",
                "known_usage_subtotal",
                "unknown_usage_trials",
                "claims",
                "orphan_claims",
                "anomalies",
                "source_drift",
                "default_domain",
            )
        },
        indent=2,
    )
)
