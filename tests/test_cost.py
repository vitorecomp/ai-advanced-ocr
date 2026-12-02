"""Unit tests for machine cost and duration formulas."""

import math

import pytest

from ocrbench.cost import cost_per_1k_pages, estimate_job_seconds, job_cost_usd


def test_cost_per_1k_pages_worked_examples() -> None:
    # $0.72/hr at 2.0 pages/s -> 7,200 pages/hr -> $0.10 per 1,000 pages.
    assert cost_per_1k_pages(0.72, 2.0) == pytest.approx(0.10)
    # $3.60/hr at 1.0 page/s -> 3,600 pages/hr -> $1.00 per 1,000 pages.
    assert cost_per_1k_pages(3.60, 1.0) == pytest.approx(1.00)
    # $0.90/hr at 0.5 pages/s -> 1,800 pages/hr -> $0.50 per 1,000 pages.
    assert cost_per_1k_pages(0.90, 0.5) == pytest.approx(0.50)


def test_job_cost_usd_worked_examples() -> None:
    # $3.60/hr = $0.001/s; 60s startup + 3,600 pages / 1.0 pps = 3,660s -> $3.66.
    assert job_cost_usd(3.60, 1.0, 3600, startup_seconds=60.0) == pytest.approx(3.66)
    # Zero pages still pays startup time: 180s at $0.90/hr = $0.045.
    assert job_cost_usd(0.90, 2.0, 0, startup_seconds=180.0) == pytest.approx(0.045)
    assert estimate_job_seconds(2.0, 100, startup_seconds=15.0) == pytest.approx(65.0)


@pytest.mark.parametrize(
    ("hourly", "pps"),
    [(-0.01, 1.0), (1.0, 0.0), (1.0, -2.0), (math.nan, 1.0), (1.0, math.inf)],
)
def test_cost_formulas_reject_invalid_numbers(hourly: float, pps: float) -> None:
    with pytest.raises(ValueError):
        cost_per_1k_pages(hourly, pps)
    with pytest.raises(ValueError):
        job_cost_usd(hourly, pps, 10)


def test_job_cost_rejects_bad_pages_or_startup() -> None:
    with pytest.raises(ValueError):
        job_cost_usd(1.0, 1.0, -1)
    with pytest.raises(ValueError):
        job_cost_usd(1.0, 1.0, True)
    with pytest.raises(ValueError):
        job_cost_usd(1.0, 1.0, 10, startup_seconds=-5.0)
