"""Benchmark scheduling, budget accounting and incremental result persistence."""

import hashlib
import json
from collections.abc import Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from threading import Condition
from typing import Any, Literal
from uuid import uuid4

from playbook.config import Settings
from playbook.eval.metrics import (
    STANDARD_MODEL_PRICES,
    aggregate_variant_metrics,
    build_dry_run_plan,
    estimate_cost_decimal,
    price_tuple_decimal,
    prices_from_run_config,
)
from playbook.eval.models import (
    METRICS_SCHEMA_VERSION,
    DryRunPlan,
    EvalProvider,
    EvalRunSummary,
    TrialExecution,
    TrialUsage,
)
from playbook.eval.runners import (
    CodexOAuthRunner,
    LLMRunner,
    MockLLMRunner,
    OpenAIAPIRunner,
    TrialInterrupted,
    check_codex_login,
    provider_instructions,
    system_instructions,
)
from playbook.eval.sandbox import TaskSandbox
from playbook.eval.scorers import (
    CodexOAuthJudge,
    DeterministicRubricJudge,
    DeterministicScorer,
    RubricJudge,
)
from playbook.exceptions import (
    BudgetExceededError,
    ConfigError,
    EvalError,
    PromptValidationError,
    RateLimitError,
    SandboxViolationError,
)
from playbook.prompts.datasets import BenchmarkSuite, BenchmarkTask, check_prompt_leakage
from playbook.prompts.loader import render_prompt, validate_ingested_evidence
from playbook.prompts.models import LoadedPromptVariant
from playbook.storage import Database, PlaybookRepository
from playbook.storage.models import EvalRunRecord, TaskResultRecord, utc_now_iso

type StopReason = BudgetExceededError | RateLimitError
type PriceRole = Literal["runner", "judge"]


_MILLION = Decimal(1_000_000)


@dataclass(eq=False)
class _Reservation:
    model: str
    role: PriceRole
    task_tokens_used: int
    tokens: int
    cost: Decimal
    output_tokens: int


class _BudgetLedger:
    def __init__(
        self,
        settings: Settings,
        *,
        runner_prices: Mapping[str, tuple[float, float, float]] | None = None,
        judge_prices: Mapping[str, tuple[float, float, float]] | None = None,
    ) -> None:
        self.settings = settings
        self.prices = (
            dict(runner_prices)
            if runner_prices is not None
            else {**STANDARD_MODEL_PRICES, **settings.model_token_prices}
        )
        self.role_prices: dict[PriceRole, dict[str, tuple[float, float, float]]] = {
            "runner": self.prices,
            "judge": dict(judge_prices) if judge_prices is not None else self.prices,
        }
        self.max_eval_usd = Decimal(str(settings.max_eval_usd))
        self.condition = Condition()
        self.tokens = 0
        self.cost = Decimal()
        self.reserved_tokens = 0
        self.reserved_cost = Decimal()
        self._active: set[_Reservation] = set()
        self.reason: StopReason | None = None

    def stop(self, reason: StopReason) -> None:
        with self.condition:
            self.reason = self.reason or reason
            self.condition.notify_all()

    def reserve(
        self,
        model: str,
        estimated_input_tokens: int,
        task_tokens_used: int,
        *,
        role: PriceRole = "runner",
        max_request_tokens: int | None = None,
        min_output_tokens: int = 1,
        full_task: bool = False,
    ) -> _Reservation:
        task_headroom = self.settings.max_tokens_per_task - task_tokens_used
        normal, cached, output = price_tuple_decimal(model, self.role_prices[role])
        input_units = Decimal(estimated_input_tokens) * max(normal, cached)
        peak_rate = max(normal, cached, output)
        if full_task:
            min_output_tokens = max(min_output_tokens, task_headroom - estimated_input_tokens)
            minimum_tokens = estimated_input_tokens + min_output_tokens
            minimum_cost = (Decimal(minimum_tokens) * peak_rate) / _MILLION
        else:
            minimum_tokens = estimated_input_tokens + min_output_tokens
            minimum_cost = (input_units + Decimal(min_output_tokens) * output) / _MILLION

        with self.condition:
            while self.reason is None:
                committed_tokens = min(self.settings.max_run_tokens - self.tokens, task_headroom)
                if max_request_tokens is not None:
                    committed_tokens = min(committed_tokens, max_request_tokens)
                committed_usd = self.max_eval_usd - self.cost
                if committed_tokens < minimum_tokens or committed_usd < minimum_cost:
                    break

                available_tokens = min(
                    committed_tokens,
                    self.settings.max_run_tokens - self.tokens - self.reserved_tokens,
                )
                available_usd = committed_usd - self.reserved_cost
                if available_tokens >= minimum_tokens and available_usd >= minimum_cost:
                    allowance = available_tokens - estimated_input_tokens
                    if full_task:
                        cost = (Decimal(available_tokens) * peak_rate) / _MILLION
                    else:
                        if (
                            output
                            and (input_units + Decimal(allowance) * output) / _MILLION
                            > available_usd
                        ):
                            allowance = max(
                                min_output_tokens,
                                int((available_usd * _MILLION - input_units) // output),
                            )
                        cost = (input_units + Decimal(allowance) * output) / _MILLION
                    reservation = _Reservation(
                        model,
                        role,
                        task_tokens_used,
                        estimated_input_tokens + allowance,
                        cost,
                        allowance,
                    )
                    self._active.add(reservation)
                    self.reserved_tokens += reservation.tokens
                    self.reserved_cost += reservation.cost
                    return reservation
                if not self._active:
                    break
                self.condition.wait()

            reason = self.reason or BudgetExceededError(
                "Insufficient token or cost budget for request."
            )
            self.stop(reason)
            raise reason

    def check_reservation(self, reservation: _Reservation) -> None:
        """Verify an active Codex launch still has unconsumed token and cost headroom."""
        with self.condition:
            if self.reason:
                raise self.reason
            if reservation.tokens <= 0 or (
                max(price_tuple_decimal(reservation.model, self.role_prices[reservation.role]))
                > Decimal()
                and reservation.cost <= Decimal()
            ):
                reason = BudgetExceededError("Codex reservation exhausted before next turn.")
                self.stop(reason)
                raise reason

    def _release(self, reservation: _Reservation) -> None:
        self._active.remove(reservation)
        self.reserved_tokens -= reservation.tokens
        self.reserved_cost = self.reserved_cost - reservation.cost if self._active else Decimal()
        self.condition.notify_all()

    def release(self, reservation: _Reservation) -> None:
        with self.condition:
            if reservation in self._active:
                self._release(reservation)

    def reconcile(self, reservation: _Reservation, actual_usage: TrialUsage) -> None:
        with self.condition:
            self._release(reservation)
            self._charge(
                reservation.model,
                actual_usage,
                reservation.task_tokens_used + actual_usage.total,
                role=reservation.role,
            )

    def consume(self, reservation: _Reservation, usage: TrialUsage) -> None:
        """Charge a completed Codex turn while retaining the launch's unused reservation."""
        with self.condition:
            cost = self._usage_cost(reservation.model, usage, role=reservation.role)
            consumed_tokens = min(reservation.tokens, usage.total)
            consumed_cost = min(reservation.cost, cost)
            reservation.tokens -= consumed_tokens
            reservation.cost -= consumed_cost
            reservation.task_tokens_used += usage.total
            self.reserved_tokens -= consumed_tokens
            self.reserved_cost -= consumed_cost
            self._charge(
                reservation.model,
                usage,
                reservation.task_tokens_used,
                role=reservation.role,
            )

    def charge(
        self, model: str, usage: TrialUsage, task_tokens: int, *, role: PriceRole = "runner"
    ) -> None:
        with self.condition:
            self._charge(model, usage, task_tokens, role=role)

    def _usage_cost(self, model: str, usage: TrialUsage, *, role: PriceRole = "runner") -> Decimal:
        return estimate_cost_decimal(
            model,
            usage.input_tokens,
            usage.cached_input_tokens,
            usage.output_tokens,
            prices=self.role_prices[role],
        )

    def _charge(
        self, model: str, usage: TrialUsage, task_tokens: int, *, role: PriceRole = "runner"
    ) -> None:
        self.tokens += usage.total
        self.cost += self._usage_cost(model, usage, role=role)
        self.condition.notify_all()
        if (
            task_tokens > self.settings.max_tokens_per_task
            or self.tokens > self.settings.max_run_tokens
            or self.cost > self.max_eval_usd
        ):
            self.reason = self.reason or BudgetExceededError(
                "Evaluation token or cost budget exceeded."
            )
            raise self.reason

    def check_stop(self) -> None:
        """Raise immediately if another trial has tripped the run breaker."""
        with self.condition:
            if self.reason:
                raise self.reason

    def check(self) -> None:
        with self.condition:
            if self.reason:
                raise self.reason
            if self.tokens >= self.settings.max_run_tokens:
                reason = BudgetExceededError("No run token budget remains.")
                self.stop(reason)
                raise reason


class EvalEngine:
    def __init__(
        self,
        settings: Settings,
        *,
        runner: LLMRunner | None = None,
        judge: RubricJudge | None = None,
        use_judge: bool = True,
    ) -> None:
        self.settings = settings
        self.runner = runner
        self.configured_judge = judge
        self.use_judge = use_judge
        self.repo = PlaybookRepository(Database(settings.db_path))
        self.last_summary: EvalRunSummary | None = None

    def dry_run(
        self,
        suite: BenchmarkSuite,
        variants: Mapping[str, LoadedPromptVariant],
        provider: EvalProvider,
        runs_per_task: int = 1,
        *,
        task_ids: list[str] | None = None,
    ) -> DryRunPlan:
        """Validate all selected variants against the entire suite before task filtering."""
        rendered = {
            key: variant.model_copy(update={"system_prompt": render_prompt(variant)})
            for key, variant in variants.items()
            if variant.system_prompt != render_prompt(variant)
        }
        violations = check_prompt_leakage(variants, suite) + check_prompt_leakage(rendered, suite)
        if violations:
            raise PromptValidationError("Prompt leakage detected:\n" + "\n".join(violations))
        for variant_id, variant in variants.items():
            if variant_id != variant.manifest.id:
                raise PromptValidationError(
                    f"Variant key does not match its manifest: {variant_id}"
                )
        validate_ingested_evidence(
            variants, self.settings.db_path, handle=self.settings.ingest_handle
        )
        selected = self._select_tasks(suite, task_ids)
        runner_settings = self._effective_runner_settings()
        judge_settings = self._effective_judge_settings()
        runner_prices, judge_prices = self._role_prices(runner_settings, judge_settings)
        plan_settings = (
            self.settings
            if runner_settings.openai_model == self.settings.openai_model
            else self.settings.model_copy(update={"openai_model": runner_settings.openai_model})
        )
        return build_dry_run_plan(
            plan_settings,
            suite.model_copy(update={"tasks": selected}),
            variants,
            provider,
            runs_per_task,
            live_judge=self._live_judge(provider),
            runner_prices=runner_prices,
            judge_model=judge_settings.judge_model,
            judge_prices=judge_prices,
        )

    @staticmethod
    def _select_tasks(suite: BenchmarkSuite, task_ids: list[str] | None) -> list[BenchmarkTask]:
        if task_ids is None:
            return suite.tasks
        unknown = set(task_ids) - {task.task_id for task in suite.tasks}
        if unknown:
            raise PromptValidationError(f"Unknown task IDs: {', '.join(sorted(unknown))}")
        return [task for task in suite.tasks if task.task_id in task_ids]

    def _effective_runner_settings(self) -> Settings:
        if isinstance(self.runner, (CodexOAuthRunner, OpenAIAPIRunner)):
            return self.runner.settings
        return self.settings

    def _effective_judge_settings(self) -> Settings:
        if isinstance(self.configured_judge, CodexOAuthJudge):
            return self.configured_judge.settings
        return self.settings

    @staticmethod
    def _role_prices(
        runner_settings: Settings, judge_settings: Settings
    ) -> tuple[dict[str, tuple[float, float, float]], dict[str, tuple[float, float, float]]]:
        runner_prices = {**STANDARD_MODEL_PRICES, **runner_settings.model_token_prices}
        judge_prices = {**STANDARD_MODEL_PRICES, **judge_settings.model_token_prices}
        return runner_prices, judge_prices

    def _live_judge(self, provider: EvalProvider) -> bool:
        if self.configured_judge is not None:
            return isinstance(self.configured_judge, CodexOAuthJudge)
        return self.use_judge and provider != "mock"

    def run(
        self,
        suite: BenchmarkSuite,
        variants: Mapping[str, LoadedPromptVariant],
        provider: EvalProvider,
        runs_per_task: int = 1,
        *,
        task_ids: list[str] | None = None,
    ) -> EvalRunSummary:
        """Run a bounded trial matrix, persisting each completed future."""
        self.last_summary = None
        plan = self.dry_run(suite, variants, provider, runs_per_task, task_ids=task_ids)
        if not (plan.within_token_budget and plan.within_cost_budget):
            raise BudgetExceededError(" ".join(plan.warnings))
        runner = (
            self.runner
            or {
                "mock": MockLLMRunner,
                "codex-oauth": lambda: CodexOAuthRunner(self.settings),
                "openai-api": lambda: OpenAIAPIRunner(self.settings),
            }[provider]()
        )
        if runner.provider != provider:
            raise PromptValidationError("Injected runner does not match the requested provider.")
        live_judge = self._live_judge(provider)
        judge = self.configured_judge or (
            CodexOAuthJudge(self.settings) if live_judge else DeterministicRubricJudge()
        )
        runner_settings = self._effective_runner_settings()
        judge_settings = self._effective_judge_settings()
        runner.preflight_check()
        verified_codex_bin = (
            runner.settings.codex_bin if isinstance(runner, CodexOAuthRunner) else None
        )
        if live_judge and judge_settings.codex_bin != verified_codex_bin:
            check_codex_login(judge_settings)
        Database(self.settings.db_path).migrate()
        runner_prices, judge_prices = self._role_prices(runner_settings, judge_settings)
        ledger = _BudgetLedger(
            self.settings, runner_prices=runner_prices, judge_prices=judge_prices
        )
        live_judge_model = (
            judge_settings.judge_model if live_judge or isinstance(judge, CodexOAuthJudge) else None
        )
        effective_prices: dict[str, list[float]] = {
            plan.model: list(ledger.role_prices["runner"][plan.model])
        }
        effective_role_prices: dict[str, Any] = {
            "runner": {
                "model": plan.model,
                "prices": list(ledger.role_prices["runner"][plan.model]),
            },
            "judge": None,
        }
        if live_judge_model is not None:
            judge_rate = list(ledger.role_prices["judge"][live_judge_model])
            effective_role_prices["judge"] = {
                "model": live_judge_model,
                "prices": judge_rate,
            }
            if live_judge_model not in effective_prices:
                effective_prices[live_judge_model] = judge_rate
        suite_sha256 = hashlib.sha256(
            json.dumps(suite.model_dump(mode="json"), sort_keys=True, ensure_ascii=True).encode(
                "utf-8"
            )
        ).hexdigest()
        run = EvalRunRecord(
            run_id=f"eval-{datetime.now(UTC):%Y%m%d-%H%M%S}-{uuid4().hex[:10]}",
            provider=provider,
            model=plan.model,
            suite_name=suite.suite_name,
            runs_per_task=runs_per_task,
            metrics_schema_version=METRICS_SCHEMA_VERSION,
            config_json={
                "plan": plan.model_dump(),
                "suite_version": suite.version,
                "suite_sha256": suite_sha256,
                "variant_hashes": {key: value.content_sha256 for key, value in variants.items()},
                "variant_instruction_hashes": {
                    key: hashlib.sha256(provider_instructions(provider, value).encode()).hexdigest()
                    for key, value in variants.items()
                },
                "variant_categories": {
                    key: value.manifest.category for key, value in variants.items()
                },
                "judge_model": live_judge_model or "deterministic",
                "effective_prices": effective_prices,
                "effective_role_prices": effective_role_prices,
            },
        )
        self.repo.upsert_eval_run(run)
        tasks = {task.task_id: task for task in self._select_tasks(suite, task_ids)}
        work = iter(
            (variant, task, index)
            for index in range(runs_per_task)
            for task in tasks.values()
            for variant in variants.values()
        )
        failure: Exception | None = None
        status: Literal["completed", "failed", "aborted_budget"] = "failed"
        try:
            with ThreadPoolExecutor(max_workers=self.settings.max_concurrency) as pool:
                active: set[Future[tuple[TaskResultRecord, ConfigError | None]]] = set()
                exhausted = False
                while active or not exhausted:
                    while (
                        not exhausted
                        and not ledger.reason
                        and not failure
                        and len(active) < self.settings.max_concurrency
                    ):
                        job = next(work, None)
                        if job is None:
                            exhausted = True
                            break
                        active.add(pool.submit(self._trial, run, runner, judge, ledger, *job))
                    if not active:
                        break
                    done, active = wait(active, return_when=FIRST_COMPLETED)
                    for future in done:
                        try:
                            result, judge_fatal = future.result()
                            self.repo.upsert_task_result(result)
                            failure = failure or judge_fatal
                        except (BudgetExceededError, RateLimitError) as exc:
                            ledger.stop(exc)
                        except Exception as exc:
                            failure = failure or exc
            if ledger.reason:
                status = "aborted_budget"
            elif failure is None:
                status = "completed"
        finally:
            run.status = status
            run.finished_at = utc_now_iso()
            run.total_tokens = ledger.tokens
            run.estimated_cost_usd = float(ledger.cost)
            self.repo.upsert_eval_run(run)
        self.last_summary = self._summarize(run, variants, tasks)
        if ledger.reason:
            raise ledger.reason
        if failure:
            raise failure
        return self.last_summary

    def _trial(
        self,
        run: EvalRunRecord,
        runner: LLMRunner,
        judge: RubricJudge,
        ledger: _BudgetLedger,
        variant: LoadedPromptVariant,
        task: BenchmarkTask,
        index: int,
    ) -> tuple[TaskResultRecord, ConfigError | None]:
        ledger.check()
        execution = TrialExecution()
        total = TrialUsage()
        judge_usage = TrialUsage()
        judge_result = None
        judge_events = []
        judge_model = self._effective_judge_settings().judge_model
        stop_reason = None
        reservation: _Reservation | None = None
        judge_status = "skipped"
        judge_error = None
        judge_fatal = None
        intent_source = "missing"

        @contextmanager
        def reserve_request(
            model: str,
            input_tokens: int,
            output_tokens: int | None = None,
            *,
            role: PriceRole = "runner",
        ) -> Iterator[int]:
            nonlocal reservation
            current = ledger.reserve(
                model,
                input_tokens,
                total.total + judge_usage.total,
                role=role,
                max_request_tokens=input_tokens + output_tokens
                if output_tokens is not None
                else None,
                min_output_tokens=16 if output_tokens is not None else 1,
                full_task=output_tokens is None,
            )
            reservation = current
            try:
                yield current.output_tokens
            except TrialInterrupted as exc:
                ledger.stop(exc.reason)
                raise
            except (BudgetExceededError, RateLimitError) as exc:
                ledger.stop(exc)
                raise
            finally:
                ledger.release(current)
                reservation = None

        def observe_runner(usage: TrialUsage) -> None:
            nonlocal total
            total = total.add(usage)
            if reservation is None:
                ledger.charge(run.model, usage, total.total, role="runner")
            elif isinstance(runner, CodexOAuthRunner):
                ledger.consume(reservation, usage)
            else:
                ledger.reconcile(reservation, usage)

        def observe_judge(usage: TrialUsage) -> None:
            nonlocal judge_usage
            judge_usage = judge_usage.add(usage)
            if reservation is None:
                ledger.charge(judge_model, usage, total.total + judge_usage.total, role="judge")
            else:
                ledger.consume(reservation, usage)

        def check_codex_turn() -> None:
            if reservation is not None:
                ledger.check_reservation(reservation)
            else:
                ledger.check()

        effective_task = (
            task
            if task.max_turns <= self.settings.max_turns
            else task.model_copy(update={"max_turns": self.settings.max_turns})
        )
        with TaskSandbox(task) as sandbox:
            try:
                if isinstance(runner, CodexOAuthRunner):
                    execution = runner.run(
                        effective_task,
                        variant,
                        sandbox,
                        observe_runner,
                        reserve=lambda inputs: reserve_request(run.model, inputs),
                        check_turn_start=check_codex_turn,
                    )
                elif isinstance(runner, OpenAIAPIRunner):
                    execution = runner.run(
                        effective_task,
                        variant,
                        sandbox,
                        observe_runner,
                        reserve=lambda inputs, outputs: reserve_request(run.model, inputs, outputs),
                        check_before_send=ledger.check_stop,
                    )
                else:
                    execution = runner.run(effective_task, variant, sandbox, observe_runner)
            except TrialInterrupted as exc:
                execution, stop_reason = exc.execution, exc.reason
                ledger.stop(exc.reason)
            except (BudgetExceededError, RateLimitError) as exc:
                stop_reason = exc
                ledger.stop(exc)
                execution.status, execution.error_message = "budget_aborted", str(exc)
            except EvalError as exc:
                execution.status, execution.error_message = "error", str(exc)
            if execution.turns > effective_task.max_turns:
                stop_reason = BudgetExceededError("Trial turn limit exceeded.")
                ledger.stop(stop_reason)
                execution.status, execution.error_message = "budget_aborted", str(stop_reason)
            try:
                final = sandbox.snapshot_final_files(sandbox.harness_injected_paths)
            except (OSError, SandboxViolationError) as exc:
                final = {}
                if stop_reason is None:
                    execution.status, execution.error_message = "error", str(exc)
            try:
                score = DeterministicScorer().score(
                    task,
                    execution,
                    sandbox.initial_files,
                    final,
                    self.settings.task_timeout_seconds,
                )
            except SandboxViolationError as exc:
                execution.status, execution.error_message = "error", str(exc)
                score = DeterministicScorer().score(
                    task,
                    execution,
                    sandbox.initial_files,
                    {},
                    self.settings.task_timeout_seconds,
                    verify_commands=False,
                )
        if execution.status == "ok":
            try:
                output = execution.final_output
                fragments = (
                    variant.manifest.id,
                    system_instructions(variant),
                    variant.system_prompt,
                    variant.static_prefix,
                    *variant.manifest.layered_skills.values(),
                )
                for value in sorted(set(fragments), key=len, reverse=True):
                    if value.strip():
                        output = output.replace(value, "[redacted]")
                if isinstance(judge, CodexOAuthJudge):
                    judge_result = judge.judge(
                        task,
                        output,
                        score,
                        observe_judge,
                        reserve=lambda inputs: reserve_request(judge_model, inputs, role="judge"),
                        check_turn_start=check_codex_turn,
                    )
                else:
                    judge_result = judge.judge(task, output, score, observe_judge)
                deterministic = judge_result.judge_model == "deterministic"
                judge_status = "deterministic" if deterministic else "ok"
                intent_source = "deterministic" if deterministic else "judge"
            except TrialInterrupted as exc:
                ledger.stop(exc.reason)
                judge_events = exc.execution.raw_events
                judge_status, judge_error = exc.execution.status, str(exc.reason)
            except (BudgetExceededError, RateLimitError) as exc:
                ledger.stop(exc)
                judge_status, judge_error = "budget_aborted", str(exc)
            except (EvalError, ConfigError, OSError) as exc:
                judge_status, judge_error = "error", str(exc)
                if isinstance(exc, ConfigError):
                    judge_fatal = exc
                elif isinstance(exc, OSError):
                    judge_fatal = ConfigError(f"Judge execution failed: {exc}")
        intent_value = judge_result.weighted_score if judge_result else None
        count = score.tool_calls_total
        no_tools = float(not task.expected_tools)
        record = TaskResultRecord(
            run_id=run.run_id,
            variant_id=variant.manifest.id,
            variant_sha256=variant.content_sha256,
            task_id=task.task_id,
            trial_index=index,
            status=execution.status,
            passed_one_shot=score.passed_all and execution.status == "ok",
            tool_calls_total=count,
            tool_calls_correct=score.tool_calls_correct,
            tool_calls_redundant=score.tool_calls_redundant,
            error_count=score.error_count,
            intent_fulfillment_score=intent_value if intent_value is not None else 0.0,
            **total.model_dump(exclude={"cache_write_input_tokens"}),
            latency_ms=execution.latency_ms,
            turns=execution.turns,
            error_message=execution.error_message,
            trace_json={
                **execution.model_dump(mode="json"),
                **score.model_dump(mode="json"),
                "cache_write_input_tokens": total.cache_write_input_tokens,
                "category": task.category,
                "expected_tools": task.expected_tools,
                "judge": judge_result.model_dump(mode="json") if judge_result else None,
                "judge_partial_events": judge_events,
                "judge_usage": judge_usage.model_dump(),
                "judge_status": judge_status,
                "judge_error": judge_error,
                "intent_score_source": intent_source,
                "intent_score_value": intent_value,
                "tool_selection_accuracy": score.tool_calls_selection_correct / count
                if count
                else no_tools,
                "argument_validity_rate": score.tool_calls_argument_valid / count
                if count
                else no_tools,
            },
        )

        return record, judge_fatal

    def _summarize(
        self,
        run: EvalRunRecord,
        variants: Mapping[str, LoadedPromptVariant],
        tasks: Mapping[str, BenchmarkTask],
    ) -> EvalRunSummary:
        prices = prices_from_run_config(run.config_json)
        rows = self.repo.list_task_results(run.run_id)
        grouped = {key: [row for row in rows if row.variant_id == key] for key in variants}
        baseline_id = (
            "baseline_standard_v1"
            if "baseline_standard_v1" in variants
            else next(
                (
                    key
                    for key, variant in variants.items()
                    if variant.manifest.category == "baseline"
                ),
                None,
            )
        )
        baseline_rows = grouped.get(baseline_id, []) if baseline_id is not None else []
        baseline = (
            aggregate_variant_metrics(baseline_rows, tasks, run.model, prices=prices)
            if baseline_rows
            else None
        )
        baseline_keys = {(row.task_id, row.trial_index) for row in baseline_rows}
        return EvalRunSummary(
            run=run,
            variants=[
                aggregate_variant_metrics(
                    group,
                    tasks,
                    run.model,
                    baseline
                    if {(row.task_id, row.trial_index) for row in group} == baseline_keys
                    else None,
                    baseline_results=(
                        baseline_rows
                        if {(row.task_id, row.trial_index) for row in group} == baseline_keys
                        else None
                    ),
                    prices=prices,
                )
                for group in grouped.values()
                if group
            ],
        )
