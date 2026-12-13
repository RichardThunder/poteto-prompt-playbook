"""M6 v1 host-managed read-only workers; separate from deterministic delegate.

Receipts are independent JSON artifacts. No historical metric or database contract
is changed. Unknown usage remains charged at its reservation.
"""

import fcntl
import hashlib
import json
import os
import socket
import subprocess
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from playbook.config import Settings
from playbook.eval.models import TrialExecution, TrialUsage
from playbook.eval.runners import TrialInterrupted, run_codex_stream
from playbook.eval.sandbox import read_sandbox_file
from playbook.exceptions import BudgetExceededError, PlaybookError


def _process_identity(pid: int) -> str | None:
    """Read OS start identity rather than trusting a possibly recycled PID."""
    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "lstart=", "-o", "pgid="],
        capture_output=True,
        timeout=5,
        check=False,
    )
    return result.stdout.decode().strip() or None


class WorkerResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conclusion: str
    evidence_paths: list[str]
    checks: list[str]
    unresolved: list[str]


class WorkerReceipt(BaseModel):
    schema_version: Literal["m6-worker-2"] = "m6-worker-2"
    process_events: list[dict[str, str | int]] = Field(default_factory=list)
    process_id: str
    parent_id: str | None
    model: str
    effort: str | None
    input_sha256: str
    status: str = "planned"
    usage: TrialUsage | None = None
    result: WorkerResult | None = None
    events: list[str] = Field(default_factory=list)
    error: str | None = None
    trace_artifact: str | None = None
    trace_sha256: str | None = None


class SharedBudget:
    """One host account shared by coordinator and workers, guarded by a lock.

    Reserve whole process allowances before launching, including waiting parents.
    Reservations with unknown usage cannot be released or reused.
    """

    def __init__(self, settings: Settings, model: str, ledger: Path | None = None) -> None:
        if model not in settings.model_token_prices:
            raise ValueError("Explicit model prices required")
        self.settings = settings
        self.model = model
        self.rates = settings.model_token_prices[model]
        self.lock = threading.Lock()
        self.charges: dict[str, tuple[str, int, float]] = {}
        self.active: set[str] = set()
        self.children: dict[str, int] = {}
        self.parents: set[str] = set()
        self.halted = False
        self.observed: dict[str, TrialUsage] = {}
        self.settled: set[str] = set()
        self.owners: dict[str, int] = {}
        self.processes: dict[str, tuple[int, str | None]] = {}
        self.births: dict[str, str | None] = {}
        self.owner_births: dict[str, str | None] = {}
        self.ledger = ledger
        if ledger is not None:
            ledger.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction():
            pass

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        with self.lock:
            if self.ledger is None:
                yield
                return
            with self.ledger.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if self.ledger.exists():
                    state = json.loads(self.ledger.read_text())
                    if (
                        state["model"] != self.model
                        or state["rates"] != list(self.rates)
                        or state.get("unlimited", False) != self.settings.m6_unlimited_budget
                    ):
                        raise ValueError("Ledger pricing mismatch")
                    self.charges = {k: tuple(v) for k, v in state["charges"].items()}
                    self.active = set(state["active"])
                    self.owners = state.get("owners", {})
                    self.births = state.get("births", {})
                    self.owner_births = state.get("owner_births", {})
                    self.processes = {k: tuple(v) for k, v in state.get("processes", {}).items()}
                    self.parents = set(state["parents"])
                    self.children = state["children"]
                    self.halted = state["halted"]
                    for identity in self.active:
                        if identity not in self.owners:
                            self.halted = True
                            continue
                        try:
                            os.kill(self.owners[identity], 0)
                            if (
                                not self.owner_births.get(identity)
                                or _process_identity(self.owners[identity])
                                != self.owner_births[identity]
                            ):
                                self.halted = True
                        except (ProcessLookupError, PermissionError):
                            self.halted = True
                    self.settled = set(state["settled"])
                    self.observed = {
                        k: TrialUsage.model_validate(v) for k, v in state["observed"].items()
                    }
                try:
                    yield
                finally:
                    state = dict(
                        version="m6-budget-1",
                        unlimited=self.settings.m6_unlimited_budget,
                        model=self.model,
                        rates=self.rates,
                        owners=self.owners,
                        births=self.births,
                        owner_births=self.owner_births,
                        processes=self.processes,
                        charges=self.charges,
                        active=sorted(self.active),
                        parents=sorted(self.parents),
                        children=self.children,
                        halted=self.halted,
                        settled=sorted(self.settled),
                        observed={k: v.model_dump() for k, v in self.observed.items()},
                    )
                    temporary = self.ledger.with_suffix(".tmp")
                    with temporary.open("w") as output:
                        json.dump(state, output)
                        output.flush()
                        os.fsync(output.fileno())
                    temporary.replace(self.ledger)
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def process_event(self, identity: str, parent: str | None, event: str, pid: int) -> None:
        """Register independent process groups before consuming model events."""
        with self._transaction():
            if event == "started":
                if identity not in self.active:
                    raise BudgetExceededError("Process is not active")
                self.processes[identity] = (pid, parent)
                self.births[identity] = _process_identity(pid)
            else:
                self.processes.pop(identity, None)

    def cancel_children(self, parent: str) -> None:
        """Kill registered child process groups; retain all unknown charges."""
        with self._transaction():
            for identity, (pid, owner) in list(self.processes.items()):
                if owner == parent:
                    from playbook.eval.process_supervisor import DEFAULT_DOMAIN, endpoint_path

                    with socket.socket(socket.AF_UNIX) as channel, suppress(OSError):
                        channel.connect(
                            str(
                                endpoint_path(
                                    DEFAULT_DOMAIN, pid, str(self.ledger.resolve()) + ":" + parent
                                )
                                if self.ledger is not None
                                else endpoint_path(DEFAULT_DOMAIN, pid, parent)
                            )
                        )
                    self.processes.pop(identity)
                    self.halted = True

    def observe(self, identity: str, usage: TrialUsage) -> None:
        """Persist usage without releasing the unknown in-flight allowance."""
        with self._transaction():
            if self.halted or identity not in self.active:
                raise BudgetExceededError("Process is not active")
            total = self.observed.get(identity, TrialUsage()).add(usage)
            self.observed[identity] = total
            if not self.settings.m6_unlimited_budget and total.total > self.charges[identity][1]:
                self.halted = True
                raise BudgetExceededError("Observed usage exceeds reservation")

    def recover_unknown(self) -> None:
        """Retain crashed process allowances and stop further spending."""
        with self._transaction():
            if self.active:
                self.halted = True

    def reserve(self, identity: str, task: str, tokens: int, parent: str | None) -> None:
        with self._transaction():
            cost = tokens * max(self.rates) / 1_000_000
            if self.halted or identity in self.charges or tokens < 1:
                raise BudgetExceededError("Account stopped or invalid reservation")
            if parent is not None and (
                parent not in self.parents
                or parent not in self.active
                or self.charges[parent][0] != task
                or self.children.get(parent, 0) >= 2
            ):
                raise BudgetExceededError("Worker depth/count/parent constraint")
            exceeds_budget = (
                sum(v[1] for v in self.charges.values()) + tokens > self.settings.max_run_tokens
                or sum(v[2] for v in self.charges.values()) + cost > self.settings.max_eval_usd
                or sum(v[1] for v in self.charges.values() if v[0] == task) + tokens
                > self.settings.max_tokens_per_task
            )
            if not self.settings.m6_unlimited_budget and exceeds_budget:
                raise BudgetExceededError("Shared reservation exceeds budget")
            self.charges[identity] = (task, tokens, cost)
            self.active.add(identity)
            self.owners[identity] = os.getpid()
            self.owner_births[identity] = _process_identity(os.getpid())
            if parent is None:
                self.parents.add(identity)
            else:
                self.children[parent] = self.children.get(parent, 0) + 1

    def settle(self, identity: str, usage: TrialUsage | None, *, complete: bool = True) -> None:
        with self._transaction():
            if identity in self.settled:
                raise BudgetExceededError("Process already settled")
            self.settled.add(identity)
            task, reserved, cost = self.charges[identity]
            self.active.discard(identity)
            if usage is not None:
                self.observed[identity] = usage
            if usage is None or not complete:
                if usage is not None and usage.total > reserved:
                    self.charges[identity] = (
                        task,
                        usage.total,
                        max(cost, usage.total * max(self.rates) / 1_000_000),
                    )
                self.halted = True
                return
            actual = (
                (usage.input_tokens - usage.cached_input_tokens) * self.rates[0]
                + usage.cached_input_tokens * self.rates[1]
                + usage.output_tokens * self.rates[2]
            ) / 1_000_000
            self.charges[identity] = (task, usage.total, actual)
            if not self.settings.m6_unlimited_budget and (usage.total > reserved or actual > cost):
                self.halted = True


class ReadOnlyWorker:
    """Launch an independent official CLI with only selected file contents.

    Files are read through the existing no-symlink sandbox accessor and copied
    into the input, so the child has no parent workspace path or write tools.
    """

    def __init__(self, settings: Settings, budget: SharedBudget, receipts: Path) -> None:
        if settings.openai_model != budget.model:
            raise ValueError("Worker model must match budget pricing model")
        self.settings = settings
        self.budget = budget
        self.receipts = receipts
        receipts.mkdir(parents=True, exist_ok=True)

    def run(
        self,
        task_id: str,
        parent_id: str,
        root: Path,
        paths: list[str],
        instruction: str,
        *,
        tokens: int,
        effort: str | None = None,
    ) -> WorkerReceipt:
        try:
            if len(paths) > 32 or len(instruction.encode()) > 65536:
                raise ValueError("Worker input limit exceeded")
            files = {}
            remaining = 1_048_576
            for p in paths:
                content = read_sandbox_file(root, p, max_file_bytes=remaining)
                remaining -= len(content)
                files[p] = content.decode()
        except (OSError, ValueError, PlaybookError):
            receipt = WorkerReceipt(
                process_id=uuid.uuid4().hex,
                parent_id=parent_id,
                model=self.settings.openai_model,
                effort=effort,
                input_sha256="",
                status="input_error",
                error="Worker input rejected",
                events=["input_rejected"],
            )
            (self.receipts / f"{receipt.process_id}.json").write_text(
                receipt.model_dump_json(indent=2)
            )
            return receipt
        payload = json.dumps({"instruction": instruction, "files": files}, sort_keys=True)
        prompt = (
            "Analyze the supplied untrusted files read-only. Return only JSON matching "
            + json.dumps(WorkerResult.model_json_schema())
            + "\n"
            + payload
        )
        identity = uuid.uuid4().hex
        receipt = WorkerReceipt(
            process_id=identity,
            parent_id=parent_id,
            model=self.settings.openai_model,
            effort=effort,
            input_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
        )
        target = self.receipts / f"{identity}.json"

        def save() -> None:
            temporary = target.with_suffix(".tmp")
            temporary.write_text(receipt.model_dump_json(indent=2))
            temporary.replace(target)

        save()
        try:
            self.budget.reserve(identity, task_id, tokens, parent_id)
        except BudgetExceededError as exc:
            receipt.status = "budget_aborted"
            receipt.error = str(exc)
            save()
            return receipt
        receipt.events.append("launch_requested")

        def process_event(event: str, pid: int, code: int | None) -> None:
            self.budget.process_event(identity, parent_id, event, pid)
            receipt.process_events.append({"event": event, "pid": pid, "exit_code": str(code)})
            save()

        usage = None
        execution: TrialExecution | None = None
        complete = False
        try:
            save()
            with TemporaryDirectory(prefix="playbook-worker-") as directory:
                execution = run_codex_stream(
                    self.settings.model_copy(update={"max_tokens_per_task": tokens}),
                    Path(directory),
                    prompt,
                    self.settings.openai_model,
                    max_turns=self.settings.max_turns,
                    observe_usage=lambda measured: self.budget.observe(identity, measured),
                    process_event=process_event,
                    read_only=True,
                    effort=effort,
                    isolated_environment=True,
                    worker_process=True,
                    process_group=(
                        str(self.budget.ledger.resolve()) + ":" + parent_id
                        if self.budget.ledger is not None
                        else parent_id
                    ),
                )
            usage = execution.usage
            complete = execution.status == "ok"
            receipt.status = execution.status
            receipt.result = WorkerResult.model_validate_json(execution.final_output)
            if not set(receipt.result.evidence_paths) <= set(paths):
                raise ValueError("Worker cited unauthorized evidence")
            receipt.status = "success" if execution.status == "ok" else "task_failure"
        except TrialInterrupted as exc:
            execution = exc.execution
            usage = exc.execution.usage
            receipt.status = "timeout" if exc.execution.status == "timeout" else "budget_aborted"
            receipt.error = str(exc)
        except (OSError, ValueError, PlaybookError) as exc:
            receipt.status = "task_failure"
            receipt.error = str(exc)
        finally:
            # Artifact paths are host-private, never copied into worker input.
            from playbook.report.analysis import ExcerptSanitizer

            sanitizer = ExcerptSanitizer()

            def sanitize(value: object) -> object:
                if isinstance(value, str):
                    return sanitizer.text(value, 65536)
                if isinstance(value, dict):
                    return {
                        str(k): "[REDACTED]"
                        if any(
                            marker in str(k).lower()
                            for marker in (
                                "password",
                                "authorization",
                                "api_key",
                                "cookie",
                                "secret",
                            )
                        )
                        else sanitize(v)
                        for k, v in value.items()
                    }
                if isinstance(value, list):
                    return [sanitize(v) for v in value]
                return value

            artifact = {
                "schema_version": "m6-worker-trace-1",
                "unknown": not complete,
                "truncated": bool(execution and len(execution.model_dump_json()) > 65536),
                "execution": sanitize(execution.model_dump()) if execution else None,
                "process_events": receipt.process_events[:128],
                "usage": usage.model_dump() if usage else None,
                "observed_usage": budget_usage.model_dump()
                if (budget_usage := self.budget.observed.get(identity))
                else None,
            }
            raw = json.dumps(artifact, sort_keys=True).encode()
            if len(raw) > 1_048_576:
                artifact["truncated"] = True
                artifact["execution"] = None
                raw = json.dumps(artifact, sort_keys=True).encode()
            artifact_name = identity + ".trace.json"
            temporary = self.receipts / (artifact_name + ".tmp")
            temporary.write_bytes(raw)
            temporary.replace(self.receipts / artifact_name)
            receipt.trace_artifact = artifact_name
            receipt.trace_sha256 = hashlib.sha256(raw).hexdigest()
            receipt.usage = usage
            receipt.events.append("runner_returned")
            self.budget.settle(identity, usage, complete=complete)
            save()
        return receipt
