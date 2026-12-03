"""The About page states the 24h model's evaluation figures in plain text.

These checks keep that text in step with the model metadata, so the page
can never show figures the evaluation does not support.
"""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ABOUT = (ROOT / "frontend" / "src" / "pages" / "About.tsx").read_text()
METADATA = json.loads((ROOT / "ml" / "models" / "learning_alliance_v2_metadata.json").read_text())
H24 = METADATA["horizons"]["24"]


@pytest.mark.parametrize("value", [
    H24["test"]["mae"],
    H24["test"]["persistence_mae"],
    H24["test"]["improvement_over_persistence_pct"],
    H24["walk_forward"]["pooled_improvement_pct"],
])
def test_about_page_figures_match_the_metadata(value):
    assert f"{value}" in ABOUT


def test_about_page_months_beating_persistence_match_the_metadata():
    beat, total = H24["test"]["months_beating_persistence"].split("/")
    assert f"<strong>{beat} of {total}</strong>" in ABOUT


def test_about_page_says_only_the_24h_forecast_is_shown():
    assert H24["available"] is True
    assert not METADATA["horizons"]["48"]["available"]
    assert not METADATA["horizons"]["72"]["available"]
    assert "48- and 72-hour forecasts are not shown" in ABOUT


def test_about_page_no_longer_claims_sample_data():
    assert "sample data" not in ABOUT.lower()
    assert "planned for future development" not in ABOUT
