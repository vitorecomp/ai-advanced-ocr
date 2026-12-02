"""Unit tests for dated GCP price file parsing."""

from pathlib import Path

import pytest

from ocrbench.errors import ManifestError
from ocrbench.pricing import find_latest_price_file, load_price_file

FIXTURE_PRICING_DIR = Path(__file__).parent / "fixtures" / "core" / "pricing" / "gcp"


def test_load_fixture_price_file() -> None:
    latest = find_latest_price_file(FIXTURE_PRICING_DIR)
    assert latest.name == "2026-12-01.yaml"
    pf = load_price_file(latest)
    assert pf.effective_date == "2026-12-01"
    assert pf.currency == "USD"
    assert pf.reference_region == "us-central1"
    assert pf.get_hourly_usd("l4", tier="on_demand") == pytest.approx(0.90)
    assert pf.get_hourly_usd("l4", tier="flex_start") == pytest.approx(0.90)
    assert pf.get_hourly_usd("cpu16", tier="flex_start") is None
    assert pf.get_hourly_usd("rtxpro6000", region="southamerica-east1", tier="spot") == (
        pytest.approx(1.80)
    )
    # Unavailable shapes with hourly_usd: null return None cleanly.
    assert pf.get_hourly_usd("l4", region="southamerica-east1", tier="on_demand") is None
    assert pf.get_hourly_usd("a100_40gb", region="southamerica-east1", tier="on_demand") is None


def test_price_file_validation_errors(tmp_path: Path) -> None:
    bad = tmp_path / "2026-12-02.yaml"
    bad.write_text("schema_version: 2\n", encoding="utf-8")
    with pytest.raises(ManifestError):
        load_price_file(bad)

    missing_ref = tmp_path / "2026-12-03.yaml"
    missing_ref.write_text(
        """schema_version: 1
effective_date: "2026-12-03"
currency: USD
reference_region: us-central1
regions:
  europe-west1:
    cpu16:
      available: true
      machine_type: c4-standard-16
      hourly_usd:
        on_demand: 0.80
""",
        encoding="utf-8",
    )
    with pytest.raises(ManifestError):
        load_price_file(missing_ref)


def test_unknown_region_shape_or_tier_raises() -> None:
    pf = load_price_file(FIXTURE_PRICING_DIR / "2026-12-01.yaml")
    with pytest.raises(ManifestError):
        pf.get_hourly_usd("l4", region="unknown-region-1")
    with pytest.raises(ManifestError):
        pf.get_hourly_usd("tpu-v5")
    with pytest.raises(ManifestError):
        pf.get_hourly_usd("l4", tier="free_tier")
