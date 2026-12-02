"""Custom exceptions for ocrbench."""


class BenchError(Exception):
    """Base error raised for benchmark configuration, schema, or execution failures."""


class ConfigError(BenchError):
    """Raised when local settings or CLI arguments are invalid."""


class ManifestError(BenchError):
    """Raised when a model, dataset, scorer, shape, or price manifest is invalid."""


class ValidationError(BenchError):
    """Raised when a result file, ledger, or artifact fails schema validation."""


class SpendingLimitError(BenchError):
    """Raised when planned cost exceeds the configured spending limit."""


class UnavailableStageError(BenchError):
    """Raised when an optional plugin stage is invoked before it is implemented."""
