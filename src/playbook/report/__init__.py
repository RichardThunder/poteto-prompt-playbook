"""Per-variant evaluation reports and cross-variant comparison summaries."""

from playbook.report.generator import ReportGenerator
from playbook.report.models import (
    REPORT_SCHEMA_VERSION,
    AblationEffect,
    FailureExcerpt,
    GeneratedReportPaths,
    ParetoEntry,
    Recommendation,
    RunReportBundle,
    TokenBreakdown,
    VariantReportData,
)

__all__ = [
    "REPORT_SCHEMA_VERSION",
    "AblationEffect",
    "FailureExcerpt",
    "GeneratedReportPaths",
    "ParetoEntry",
    "Recommendation",
    "ReportGenerator",
    "RunReportBundle",
    "TokenBreakdown",
    "VariantReportData",
]
