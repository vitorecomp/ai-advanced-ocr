"""Cost and duration formulas for OCR benchmark machine execution."""

import math

from ocrbench.constants import SECONDS_PER_HOUR


def _require_finite_non_negative(name: str, value: float) -> float:
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{name} must be finite and >= 0, got {value!r}")
    return float(value)


def _require_positive_rate(name: str, value: float) -> float:
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"{name} must be finite and > 0, got {value!r}")
    return float(value)


def cost_per_1k_pages(hourly_price_usd: float, pages_per_second: float) -> float:
    """Return steady-state machine cost in USD per 1,000 pages.

    Formula: hourly_price / (pages_per_second * 3,600) * 1,000.
    """
    price = _require_finite_non_negative("hourly_price_usd", hourly_price_usd)
    pps = _require_positive_rate("pages_per_second", pages_per_second)
    return price / (pps * SECONDS_PER_HOUR) * 1000.0


def job_cost_usd(
    hourly_price_usd: float,
    pages_per_second: float,
    num_pages: int,
    startup_seconds: float = 0.0,
) -> float:
    """Return total machine cost in USD for a job of num_pages pages.

    Formula: hourly_price * (startup_seconds + N / pages_per_second) / 3,600.
    """
    price = _require_finite_non_negative("hourly_price_usd", hourly_price_usd)
    pps = _require_positive_rate("pages_per_second", pages_per_second)
    if isinstance(num_pages, bool) or not isinstance(num_pages, int) or num_pages < 0:
        raise ValueError(f"num_pages must be an integer >= 0, got {num_pages!r}")
    startup = _require_finite_non_negative("startup_seconds", startup_seconds)
    return price * (startup + (num_pages / pps)) / SECONDS_PER_HOUR


def estimate_job_seconds(
    pages_per_second: float,
    num_pages: int,
    startup_seconds: float = 0.0,
) -> float:
    """Return estimated wall seconds for startup plus num_pages at pages_per_second."""
    pps = _require_positive_rate("pages_per_second", pages_per_second)
    if isinstance(num_pages, bool) or not isinstance(num_pages, int) or num_pages < 0:
        raise ValueError(f"num_pages must be an integer >= 0, got {num_pages!r}")
    startup = _require_finite_non_negative("startup_seconds", startup_seconds)
    return startup + (num_pages / pps)
