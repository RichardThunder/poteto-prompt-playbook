"""Summarize delegation approval receipts without exporting raw events."""

from collections import defaultdict
from collections.abc import Sequence

from playbook.report.models import DelegationApprovalEvidence, MatchedApprovalComparison
from playbook.storage.models import TaskResultRecord

# Codex emits this host-side error before dispatch, with no MCP tool result.
_APPROVAL_REFUSAL = "MCP tool call requires approval, but approval policy is never"


def _delegation_evidence(row: TaskResultRecord) -> tuple[int, int, bool]:
    trace = row.trace_json
    events = trace.get("raw_events")
    if not isinstance(events, list):
        return 0, 0, False
    denied = other = 0
    started: set[str] = set()
    completed: set[str] = set()
    for event in events:
        if not isinstance(event, dict) or not isinstance(item := event.get("item"), dict):
            continue
        if (item.get("type"), item.get("server"), item.get("tool")) != (
            "mcp_tool_call",
            "playbook_delegate",
            "delegate",
        ):
            continue
        identity = item.get("id")
        if event.get("type") == "item.started" and isinstance(identity, str):
            started.add(identity)
        if event.get("type") != "item.completed":
            continue
        if isinstance(identity, str):
            if identity in completed:
                continue
            completed.add(identity)
        error = item.get("error")
        if (
            item.get("status") == "failed"
            and "result" in item
            and item["result"] is None
            and isinstance(error, dict)
            and error.get("message") == _APPROVAL_REFUSAL
        ):
            denied += 1
        else:
            other += 1
    calls = trace.get("tool_call_facts", trace.get("tool_calls"))
    delegation_calls = (
        [call for call in calls if isinstance(call, dict) and call.get("tool") == "delegate"]
        if isinstance(calls, list)
        else []
    )
    complete = (
        bool(events)
        and isinstance(calls, list)
        and len(calls) == row.tool_calls_total
        and trace.get("raw_events_truncated") is False
        and trace.get("tool_trace_truncated") is False
        and len(delegation_calls) == denied + other
        and (denied + other) == len(completed)
        and started <= completed
        and sum(call.get("is_error") is True for call in delegation_calls) >= denied
    )
    return denied, other, complete


def delegation_approval_by_category(
    rows: Sequence[TaskResultRecord],
    categories: dict[str, str],
    delegation_tasks: set[str],
    *,
    affected_categories: set[str] | None = None,
) -> dict[str, DelegationApprovalEvidence]:
    """Count evidence for categories with confirmed denials somewhere in the run."""
    by_category: dict[str, DelegationApprovalEvidence] = defaultdict(
        lambda: DelegationApprovalEvidence(
            trials=0,
            trials_with_denial=0,
            trials_all_calls_denied=0,
            denied_calls=0,
            other_completed_calls=0,
            trials_with_incomplete_evidence=0,
        )
    )
    for row in rows:
        evidence = by_category[categories[row.task_id]]
        denied, other, complete = _delegation_evidence(row)
        evidence.trials += 1
        evidence.denied_calls += denied
        evidence.other_completed_calls += other
        evidence.trials_with_denial += bool(denied)
        evidence.trials_all_calls_denied += bool(
            complete and denied and not other and row.task_id in delegation_tasks
        )
        evidence.trials_with_incomplete_evidence += not complete
    return {
        category: evidence
        for category, evidence in by_category.items()
        if (
            category in affected_categories
            if affected_categories is not None
            else evidence.denied_calls
        )
    }


def matched_approval_comparison(
    rows: Sequence[TaskResultRecord], baseline: Sequence[TaskResultRecord]
) -> MatchedApprovalComparison | None:
    """Compare identical nonempty observed task and trial sets."""
    if not rows or {(row.task_id, row.trial_index) for row in rows} != {
        (row.task_id, row.trial_index) for row in baseline
    }:
        return None
    if all(row.status == "budget_aborted" for row in rows) or all(
        row.status == "budget_aborted" for row in baseline
    ):
        return None
    trials = len(rows)
    passes = sum(row.passed_one_shot for row in rows)
    baseline_passes = sum(row.passed_one_shot for row in baseline)
    tokens = sum(row.input_tokens + row.output_tokens for row in rows)
    baseline_tokens = sum(row.input_tokens + row.output_tokens for row in baseline)
    return MatchedApprovalComparison(
        trials=trials,
        passes=passes,
        baseline_passes=baseline_passes,
        pass_rate=passes / trials,
        baseline_pass_rate=baseline_passes / trials,
        pass_rate_delta=(passes - baseline_passes) / trials,
        runner_tokens=tokens,
        baseline_runner_tokens=baseline_tokens,
        runner_token_delta=tokens - baseline_tokens,
        runner_token_delta_pct=100 * (tokens - baseline_tokens) / baseline_tokens
        if baseline_tokens
        else None,
    )
