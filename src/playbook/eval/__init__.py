"""Sandboxed LLM evaluation engine, scorers, and metric aggregation."""

from playbook.eval.engine import EvalEngine
from playbook.eval.metrics import (
    STANDARD_MODEL_PRICES,
    aggregate_variant_metrics,
    build_dry_run_plan,
    estimate_cost_usd,
    prices_from_run_config,
)
from playbook.eval.models import (
    METRICS_SCHEMA_VERSION,
    CategoryMetrics,
    DryRunPlan,
    EvalProvider,
    EvalRunSummary,
    TrialExecution,
    TrialUsage,
    VariantMetrics,
)

__all__ = [
    "METRICS_SCHEMA_VERSION",
    "STANDARD_MODEL_PRICES",
    "CategoryMetrics",
    "DryRunPlan",
    "EvalEngine",
    "EvalProvider",
    "EvalRunSummary",
    "TrialExecution",
    "TrialUsage",
    "VariantMetrics",
    "aggregate_variant_metrics",
    "build_dry_run_plan",
    "estimate_cost_usd",
    "prices_from_run_config",
]
