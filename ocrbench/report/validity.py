"""Shared accuracy result validity threshold and status formatting helpers."""

from collections.abc import Mapping
from typing import Any

from ocrbench.constants import SPEED_MAX_FAILED_PAGE_RATIO

ACCURACY_MAX_FAILED_PAGE_RATIO = SPEED_MAX_FAILED_PAGE_RATIO


def accuracy_failed_rate(pages: Mapping[str, Any] | None) -> float:
    """Return failed page fraction (failed / total), or 0.0 when total <= 0."""
    if not isinstance(pages, Mapping):
        return 0.0
    total = int(pages.get("total") or 0)
    failed = int(pages.get("failed") or 0)
    if total <= 0:
        return 0.0
    return failed / total


def is_accuracy_valid(status: str, pages: Mapping[str, Any] | None) -> bool:
    """Return True if an accuracy result finished with <= 1% failed pages."""
    if status != "finished":
        return False
    return accuracy_failed_rate(pages) <= ACCURACY_MAX_FAILED_PAGE_RATIO


def is_accuracy_row_valid(row: Mapping[str, Any]) -> bool:
    """Return True if a report/site accuracy row represents a valid finished result."""
    status = str(row.get("status", ""))
    if status != "finished":
        return False
    raw_valid = row.get("valid")
    if isinstance(raw_valid, bool):
        return raw_valid
    return is_accuracy_valid(status, row.get("pages"))


def accuracy_row_failed_rate(row: Mapping[str, Any]) -> float:
    """Return the failed page fraction for a report/site accuracy row."""
    raw_rate = row.get("failed_rate")
    if isinstance(raw_rate, (int, float)) and not isinstance(raw_rate, bool):
        return float(raw_rate)
    return accuracy_failed_rate(row.get("pages"))


def format_accuracy_invalid_label(row: Mapping[str, Any]) -> str:
    """Return the short invalid badge/parenthetical label with failed percentage."""
    rate = accuracy_row_failed_rate(row)
    return f"invalid: {rate * 100.0:.1f}% failed"


def format_accuracy_status(row: Mapping[str, Any]) -> str:
    """Format accuracy status string, marking >1% failed finished runs as invalid."""
    status = str(row.get("status", ""))
    if status != "finished" or is_accuracy_row_valid(row):
        return status
    return f"finished ({format_accuracy_invalid_label(row)})"
