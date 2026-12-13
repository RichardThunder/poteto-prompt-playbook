"""Domain exception hierarchy for Poteto Agent Prompt Playbook."""


class PlaybookError(Exception):
    """Base exception for all domain errors in playbook."""


class ConfigError(PlaybookError):
    """Raised when configuration values are invalid or missing."""


class StorageError(PlaybookError):
    """Raised when database migration or persistence fails."""


class IngestError(PlaybookError):
    """Raised when scraping or link extraction fails."""


class UserHandoffRequiredError(IngestError):
    """Raised when ego-browser requires human login or verification handoff."""


class RateLimitError(PlaybookError):
    """Raised when an external endpoint or LLM provider throttles requests."""


class PromptValidationError(PlaybookError):
    """Raised when a prompt variant schema or template is invalid."""


class BudgetExceededError(PlaybookError):
    """Raised when an evaluation run exceeds configured token or cost limits."""


class SandboxViolationError(PlaybookError):
    """Raised when an evaluation tool attempts to escape its sandbox."""


class AnalysisError(PlaybookError):
    """Raised when source analysis or evidence verification fails."""


class EvalError(PlaybookError):
    """Raised when an evaluation provider or verifier cannot complete its work."""


class ReportError(PlaybookError):
    """Raised when persisted evaluation data cannot be reported safely."""
