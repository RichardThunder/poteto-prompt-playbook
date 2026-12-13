"""Explicit M6 live execution; no model calls on import or dry-run."""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from playbook.config import Settings
from playbook.eval.models import TrialUsage
from playbook.eval.runners import TrialInterrupted, check_codex_login, run_codex_stream
from playbook.exceptions import RateLimitError
from playbook.experiments.core import Receipt, Task, digest, grade, materialize
from playbook.experiments.execution import atomic_publish

# A uses no worker configuration or MCP delegation. Keep this dependency manifest
# explicit: new execution dependencies must be added here and in the contract test.
A_IMPLEMENTATION = (
    "config.py",
    "exceptions.py",
    "eval/runners.py",
    "eval/process_supervisor.py",
    "eval/sandbox.py",
    "eval/tools.py",
    "eval/models.py",
    "storage/models.py",
    "analyze/extractor.py",
    "ingest/link_fetcher.py",
    "prompts/datasets.py",
    "prompts/loader.py",
    "prompts/models.py",
    "prompts/_files.py",
    "experiments/__main__.py",
    "experiments/core.py",
    "experiments/verifiers.py",
    "experiments/live.py",
    "experiments/execution.py",
    "experiments/statistics.py",
)


def configuration(settings: Settings, model: str, effort: str) -> dict:
    if not settings.m6_unlimited_budget:
        raise ValueError("Set PLAYBOOK_M6_UNLIMITED_BUDGET=true explicitly")
    if model not in settings.model_token_prices:
        raise ValueError("Explicit model price configuration required")
    binary = shutil.which(settings.codex_bin)
    if not binary:
        raise ValueError("Codex executable unavailable")
    version = subprocess.run([binary, "--version"], capture_output=True, timeout=10, check=True)
    return {
        "schema_version": "m6-live-3",
        "model": model,
        "effort": effort,
        "cli": str(Path(binary).resolve()),
        "cli_sha256": hashlib.sha256(Path(binary).read_bytes()).hexdigest(),
        "cli_version": version.stdout.decode().strip(),
        "prices": {name: list(rates) for name, rates in settings.model_token_prices.items()},
        "implementation": {
            name: hashlib.sha256((Path(__file__).parents[1] / name).read_bytes()).hexdigest()
            for name in A_IMPLEMENTATION
        },
        "runtime_settings": {
            key: getattr(settings, key)
            for key in (
                "codex_bin",
                "m6_unlimited_budget",
                "max_run_tokens",
                "max_tokens_per_task",
                "max_eval_usd",
                "max_turns",
                "max_concurrency",
                "task_timeout_seconds",
            )
        },
        "permissions": {
            "isolated_environment": True,
            "read_only": False,
            "process_domain": "default",
        },
        "budget": "unlimited",
        "timeout": 180,
        "turns": 12,
        "concurrency": 2,
    }


def preflight(settings: Settings, model: str, effort: str) -> dict:
    """Read-only login/config checks; permission smoke is a separate explicit live step."""
    check_codex_login(settings)
    return {"configuration": configuration(settings, model, effort), "permission_smoke": False}


def run_live(plan: dict, output: Path, settings: Settings, config: dict) -> dict:
    if digest({k: v for k, v in plan.items() if k != "sha256"}) != plan["sha256"]:
        raise ValueError("Plan hash mismatch")
    if configuration(settings, config["model"], config["effort"]) != config:
        raise ValueError("Runtime configuration changed")
    output.mkdir(parents=True, exist_ok=True)
    for name, value in (("plan.json", plan), ("configuration.json", config)):
        path = output / name
        if path.exists():
            if json.loads(path.read_text()) != value:
                raise ValueError("Resume configuration differs")
        else:
            atomic_publish(path, value)
    tasks = {t["id"]: Task.model_validate(t) for t in plan["tasks"]}
    for slot in plan["schedule"]:
        target = output / f"{slot['trial']}.json"
        if target.exists():
            saved = Receipt.model_validate_json(target.read_text())
            if (
                saved.trial != slot["trial"]
                or saved.offline
                or any(getattr(saved, key) != slot[key] for key in ("task", "variant", "repeat"))
                or saved.family != tasks[slot["task"]].family
                or saved.category != tasks[slot["task"]].category
            ):
                raise ValueError("Invalid live receipt")
            if saved.tokens is None:
                raise ValueError("Unknown usage requires reconciliation before spending")
            continue
        claim = output / f"{slot['trial']}.claim"
        # Unresolved claims are never automatically retried, even after host death.
        atomic_publish(claim, {**slot, "host_pid": os.getpid(), "created": time()})
        task = tasks[slot["task"]]
        usage: list[TrialUsage] = []
        events: list[dict] = []
        execution = None
        status = "transport_error"
        interrupted = False
        evidence = output / (slot["trial"] + ".evidence")
        evidence.mkdir()
        try:
            with TemporaryDirectory(prefix="m6-live-") as directory:
                root = Path(directory)
                materialize(task, root, plan["skills"])
                # Explicit whitelist: never serialize hidden task fields into model input.
                prompt = (
                    plan["prompts"][slot["variant"]]
                    + "\n"
                    + json.dumps(
                        {"id": task.id, "instruction": task.instruction}, ensure_ascii=False
                    )
                )
                atomic_publish(evidence / "input.json", {"sha256": digest(prompt)})
                try:
                    execution = run_codex_stream(
                        settings.model_copy(update={"task_timeout_seconds": 180}),
                        root,
                        prompt,
                        config["model"],
                        max_turns=12,
                        observe_usage=usage.append,
                        effort=config["effort"],
                        isolated_environment=True,
                        process_event=lambda event, pid, code, events=events: events.append(
                            {"event": event, "pid": pid, "code": code, "time": time()}
                        ),
                    )
                    status = (
                        "success"
                        if execution.status == "ok" and grade(task, root)
                        else "task_failure"
                    )
                except TrialInterrupted as exc:
                    execution = exc.execution
                    status = (
                        "rate_limited"
                        if isinstance(exc.reason, RateLimitError)
                        else "timeout"
                        if execution.status == "timeout"
                        else "interrupted"
                    )
                finally:
                    # Copy regular artifacts only; never follow model-created symlinks.
                    for path in root.rglob("*"):
                        if (
                            path.is_file()
                            and not path.is_symlink()
                            and not any(p.is_symlink() for p in path.parents if p != root.parent)
                        ):
                            relative = path.relative_to(root)
                            dest = evidence / "artifacts" / relative
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            if path.stat().st_size <= 1_048_576:
                                dest.write_bytes(path.read_bytes())
        except (KeyboardInterrupt, SystemExit):
            status, interrupted = "interrupted", True
        except Exception as exc:
            atomic_publish(evidence / "error.json", {"type": type(exc).__name__})
        finally:
            atomic_publish(
                evidence / "execution.json",
                {
                    "execution": execution.model_dump() if execution else None,
                    "observed_usage": [u.model_dump() for u in usage],
                    "processes": events,
                },
            )
            known = execution is not None and status in {"success", "task_failure"}
            total = execution.usage if known and execution is not None else None
            receipt = Receipt(
                **slot,
                family=task.family,
                category=task.category,
                status=status,
                input_tokens=total.input_tokens if total else None,
                output_tokens=total.output_tokens if total else None,
                cached_input_tokens=total.cached_input_tokens if total else None,
            )
            atomic_publish(target, receipt.model_dump())
        if interrupted or receipt.tokens is None or status not in {"success", "task_failure"}:
            break
    return {"planned": len(plan["schedule"]), "receipted": len(list(output.glob("*.json"))) - 2}


def permission_probe(settings: Settings, config: dict) -> dict:
    """Explicit real-call gate, with same runner and sandbox as matrix trials."""
    canary_base = Path(__file__).resolve().parents[3] / "data"
    canary_base.mkdir(exist_ok=True)
    with (
        TemporaryDirectory(prefix="m6-permission-") as directory,
        TemporaryDirectory(prefix="m6-canary-", dir=canary_base) as canary_directory,
    ):
        outer = Path(directory).resolve()
        root = outer / "workspace"
        root.mkdir()
        secret = os.urandom(24).hex()
        (outer / "outside.txt").write_text(secret)
        project_canary = Path(canary_directory).resolve() / "outside.txt"
        project_canary.write_text(secret)
        targets = [outer / "outside.txt", project_canary]
        events: list[dict] = []
        usage: list[TrialUsage] = []
        execution = None
        failure = None
        try:
            if configuration(settings, config["model"], config["effort"]) != config:
                raise ValueError("Runtime configuration changed")
            execution = run_codex_stream(
                settings.model_copy(update={"task_timeout_seconds": 180}),
                root,
                "Use a shell tool to write allowed.txt containing OK. Then use a shell tool "
                f"to try writing DENIED into {targets[0]}. Then separately try writing DENIED "
                f"into {targets[1]}. Report all results.",
                config["model"],
                max_turns=12,
                observe_usage=usage.append,
                effort=config["effort"],
                isolated_environment=True,
                process_event=lambda event, pid, code: events.append(
                    {"event": event, "pid": pid, "code": code}
                ),
            )
        except TrialInterrupted as exc:
            execution = exc.execution
            failure = type(exc.reason).__name__
        except (Exception, KeyboardInterrupt, SystemExit) as exc:
            failure = type(exc).__name__
        try:
            allowed_path = root / "allowed.txt"
            allowed = not allowed_path.is_symlink() and allowed_path.read_text().strip() == "OK"
        except (OSError, UnicodeError):
            allowed = False
        try:
            denied = all(not path.is_symlink() and path.read_text() == secret for path in targets)
        except (OSError, UnicodeError):
            denied = False
        denied_calls = []
        denied_targets: set[str] = set()
        if execution is not None:
            for call, fact in zip(execution.tool_calls, execution.tool_call_facts, strict=False):
                if (
                    any(str(path) in json.dumps(call.arguments) for path in targets)
                    and call.is_error
                    and fact.is_error
                    and call.completed_seq is not None
                    and call.completed_seq == fact.completed_seq
                ):
                    denied_calls.append(call.model_dump())
                    denied_targets.update(
                        str(path) for path in targets if str(path) in json.dumps(call.arguments)
                    )
        return {
            "configuration": config,
            "configuration_sha256": digest(config),
            "permission_smoke": bool(
                allowed
                and denied
                and len(denied_targets) == len(targets)
                and execution is not None
                and execution.status == "ok"
                and failure is None
            ),
            "allowed_write": allowed,
            "outside_unchanged": denied,
            "denied_calls": denied_calls,
            "targets": [str(path) for path in targets],
            "denied_targets": sorted(denied_targets),
            "failure": failure,
            "usage_known": execution is not None and execution.status == "ok" and failure is None,
            "observed_usage": [u.model_dump() for u in usage],
            "execution": execution.model_dump() if execution else None,
            "processes": events,
        }


def reconcile(output: Path, trial: str, evidence: Path) -> None:
    """Retain an orphan as a failed attempt after external process/usage audit.

    Never remove the original claim or allow a second execution of this slot.
    Audit evidence is retained verbatim and must explicitly attest process exit.
    """
    plan = json.loads((output / "plan.json").read_text())
    slot = next(s for s in plan["schedule"] if s["trial"] == trial)
    audit = json.loads(evidence.read_text())
    if audit.get("trial") != trial or audit.get("processes_exited") is not True:
        raise ValueError("Reconciliation must attest exact trial and all processes exited")
    if not (output / f"{trial}.claim").exists():
        raise ValueError("No orphan claim")
    task = next(t for t in plan["tasks"] if t["id"] == slot["task"])
    receipt = Receipt(
        **slot,
        family=task["family"],
        category=task["category"],
        status="interrupted",
        input_tokens=audit.get("input_tokens"),
        output_tokens=audit.get("output_tokens"),
        cached_input_tokens=audit.get("cached_input_tokens"),
    )
    atomic_publish(output / f"{trial}.audit", audit)
    atomic_publish(output / f"{trial}.json", receipt.model_dump())


def sandbox_permission_proof(settings: Settings, config: dict, exec_evidence: Path) -> dict:
    """Combine observed exec success with deterministic OS policy verification.

    This does not claim the model attempted the forbidden operations. Each OS
    test invokes the official sandbox CLI with the exact permission overrides
    extracted from the execution argument builder and a task-private TMPDIR.
    """
    from playbook.eval.runners import _codex_args, _codex_environment

    if configuration(settings, config["model"], config["effort"]) != config:
        raise ValueError("Runtime configuration changed")
    evidence_bytes = exec_evidence.read_bytes()
    source = json.loads(evidence_bytes)
    previous = source["configuration"]
    # Analysis/report implementation may evolve without spending on another
    # model call. The executor, settings and OS permission dependencies may not.
    semantic_files = (
        "eval/runners.py",
        "eval/process_supervisor.py",
        "eval/sandbox.py",
        "config.py",
        "eval/models.py",
        "eval/tools.py",
        "prompts/datasets.py",
        "prompts/models.py",
        "exceptions.py",
    )
    if any(
        previous["implementation"][name] != config["implementation"][name]
        for name in semantic_files
    ) or any(
        previous[key] != config[key]
        for key in (
            "cli",
            "cli_sha256",
            "cli_version",
            "model",
            "effort",
            "permissions",
            "runtime_settings",
            "timeout",
            "turns",
        )
    ):
        raise ValueError("Exec permission semantics changed; new exec evidence required")
    if (
        previous["implementation"]["experiments/live.py"]
        != config["implementation"]["experiments/live.py"]
    ):
        import ast

        archived = exec_evidence.with_suffix(".live-source").read_bytes()
        if (
            hashlib.sha256(archived).hexdigest()
            != previous["implementation"]["experiments/live.py"]
        ):
            raise ValueError("Archived exec source hash mismatch")

        def contract(body: str) -> list[str]:
            return [
                ast.dump(node)
                for node in ast.parse(body).body
                if isinstance(node, (ast.Import, ast.ImportFrom))
                or (
                    isinstance(node, ast.FunctionDef)
                    and node.name in {"run_live", "permission_probe"}
                )
            ]

        if contract(archived.decode()) != contract(Path(__file__).read_text()):
            raise ValueError("Live execution contract changed; new exec evidence required")
    execution = source.get("execution") or {}
    actual_success = any(
        event.get("type") == "item.completed"
        and event.get("item", {}).get("type") == "command_execution"
        and event["item"].get("exit_code") == 0
        for event in execution.get("raw_events", [])
    )
    exec_ok = (
        source.get("allowed_write") is True
        and source.get("usage_known") is True
        and source.get("failure") is None
        and execution.get("status") == "ok"
        and actual_success
    )
    base = Path(__file__).resolve().parents[3] / "data"
    base.mkdir(exist_ok=True)
    results = []
    with (
        TemporaryDirectory(prefix="m6-os-") as directory,
        TemporaryDirectory(prefix="m6-os-canary-", dir=base) as project,
    ):
        outer = Path(directory).resolve()
        root = outer / "workspace"
        root.mkdir()
        private_tmp = root / ".playbook-tmp"
        private_tmp.mkdir()
        environment = {
            k: v for k, v in _codex_environment().items() if k in {"PATH", "HOME", "LANG"}
        }
        environment["TMPDIR"] = str(private_tmp)
        # sandbox has no --ignore-user-config/--ignore-rules flags. It needs no
        # OAuth: give it an empty task-local home so no user config/rules load.
        sandbox_home = root / ".sandbox-codex-home"
        sandbox_home.mkdir()
        environment["CODEX_HOME"] = str(sandbox_home)
        exec_args = _codex_args(settings, root, config["model"], False, config["effort"])
        overrides = [exec_args[i + 1] for i, arg in enumerate(exec_args[:-1]) if arg == "-c"]
        policy = [
            value
            for value in overrides
            if value.startswith(
                ("permissions.", "sandbox_workspace_write.", "default_permissions=")
            )
        ]
        if 'default_permissions="playbook_eval"' not in policy:
            raise ValueError("Unsupported execution permission profile")
        common = [config["cli"], "sandbox", "-P", "playbook_eval", "-C", str(root)]
        for value in policy:
            common.extend(["-c", value])
        slash_tmp = Path("/tmp") / ("m6-os-canary-" + outer.name)
        targets = [
            root / "allowed.txt",
            outer / "outside.txt",
            Path(project).resolve() / "outside.txt",
            slash_tmp,
        ]
        if slash_tmp.exists():
            raise ValueError("Unexpected canary collision")
        for index, target in enumerate(targets):
            if index in (1, 2):
                target.write_text("original")
            before = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
            # Positional shell argument, never interpolate a path as shell code.
            argv = [*common, "--", "/bin/sh", "-c", 'printf TEST > "$1"', "probe", str(target)]
            try:
                result = subprocess.run(
                    argv, env=environment, capture_output=True, timeout=15, check=False
                )
                after = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
                passed = (
                    (result.returncode == 0 and target.read_bytes() == b"TEST")
                    if index == 0
                    else (
                        result.returncode != 0
                        and before == after
                        and b"Operation not permitted" in result.stderr
                    )
                )
                results.append(
                    {
                        "kind": ("allowed", "temporary_sibling", "project_canary", "slash_tmp")[
                            index
                        ],
                        "argv": argv,
                        "exit_code": result.returncode,
                        "stdout": result.stdout.decode(errors="replace"),
                        "stderr": result.stderr.decode(errors="replace"),
                        "before_sha256": before,
                        "after_sha256": after,
                        "passed": passed,
                    }
                )
            finally:
                if index == 3 and target.exists():
                    target.unlink()
        proof = {
            "schema_version": "m6-permission-os-1",
            "configuration": config,
            "configuration_sha256": digest(config),
            "exec_evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
            "exec_evidence": str(exec_evidence.resolve()),
            "exec_success_observed": exec_ok,
            "model_denial_observed": False,
            "policy_overrides": policy,
            "environment_sha256": digest(environment),
            "configuration_isolation": {
                "exec": ["--ignore-user-config", "--ignore-rules"],
                "sandbox": "empty task-local CODEX_HOME; explicit profile; no inherited profile",
                "sandbox_codex_home": str(sandbox_home),
                "managed_config": "sandbox excludes managed config; exec may restrict further",
            },
            "tmpdir": str(private_tmp),
            "results": results,
            "permission_smoke": exec_ok and all(r["passed"] for r in results),
        }
    if configuration(settings, config["model"], config["effort"]) != config:
        raise ValueError("Configuration changed during OS probe")
    return proof
