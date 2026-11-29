"""Tests for error-by-concentration reporting (change 6)."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from error_bands import CONCENTRATION_BANDS, concentration_band_errors

ROOT = Path(__file__).resolve().parents[2]


def test_values_go_into_the_right_band_including_boundaries():
    actual = [0, 11.9, 12, 34.9, 35, 74.9, 75, 149.9, 150, 600]
    table = concentration_band_errors(actual, actual, actual)
    assert table["rows"].tolist() == [2, 2, 2, 2, 2]
    assert table["band"].tolist() == [label for label, _, _ in CONCENTRATION_BANDS]


def test_zero_actual_values_are_counted_in_the_very_low_band():
    table = concentration_band_errors([0.0, 0.0], [5.0, 7.0], [1.0, 1.0])
    very_low = table.iloc[0]
    assert very_low["rows"] == 2
    assert very_low["model_mae"] == pytest.approx(6.0)
    assert very_low["model_bias"] == pytest.approx(6.0)  # over-predicts clean air


def test_empty_bands_are_kept_and_marked_missing():
    table = concentration_band_errors([200.0], [180.0], [150.0])
    assert table["rows"].tolist() == [0, 0, 0, 0, 1]
    assert table.iloc[0][["model_mae", "persistence_mae", "improvement_pct"]].isna().all()


def test_improvement_and_bias():
    # actual 100: model off by 10 (over), persistence off by 20
    table = concentration_band_errors([100.0, 100.0], [110.0, 110.0], [80.0, 120.0])
    high = table[table["band"] == "high (75-150)"].iloc[0]
    assert high["model_mae"] == pytest.approx(10.0)
    assert high["persistence_mae"] == pytest.approx(20.0)
    assert high["improvement_pct"] == pytest.approx(50.0)
    assert high["model_bias"] == pytest.approx(10.0)


def test_bands_cover_every_row():
    rng = np.random.default_rng(0)
    actual = rng.uniform(0, 600, 500)
    table = concentration_band_errors(actual, actual + 1, actual - 1)
    assert table["rows"].sum() == 500


# ---------- the saved report reproduces the official test results ----------

REPORT = ROOT / "ml/reports/error_by_concentration.csv"


@pytest.mark.skipif(not REPORT.exists(), reason="report_error_bands.py not run")
@pytest.mark.parametrize("model, metadata_file", [
    ("DHA (Learning Alliance) v2", "learning_alliance_v2_metadata.json"),
    ("Model Town v2", "model_town_v2_metadata.json"),
])
def test_band_report_matches_recorded_test_mae(model, metadata_file):
    report = pd.read_csv(REPORT)
    meta = json.loads((ROOT / "ml/models" / metadata_file).read_text())

    for horizon, info in meta["horizons"].items():
        if "test" not in info:
            continue
        bands = report[(report["model"] == model) & (report["horizon"] == int(horizon))
                       & (report["grouped_by"] == "actual")]
        filled = bands[bands["rows"] > 0]
        overall_mae = (filled["model_mae"] * filled["rows"]).sum() / filled["rows"].sum()

        assert bands["rows"].sum() == info["test"]["rows"], (model, horizon)
        assert overall_mae == pytest.approx(info["test"]["mae"], abs=0.01), (model, horizon)


def test_grouping_by_current_reading():
    # actual 100 in both rows; current readings 10 and 200 land in different bands
    table = concentration_band_errors([100.0, 100.0], [90.0, 150.0], [10.0, 200.0],
                                      group_by=[10.0, 200.0])
    assert table["rows"].tolist() == [1, 0, 0, 0, 1]
    assert table.iloc[0]["persistence_bias"] == pytest.approx(-90.0)
    assert table.iloc[4]["model_bias"] == pytest.approx(50.0)


@pytest.mark.skipif(not REPORT.exists(), reason="report_error_bands.py not run")
def test_both_groupings_cover_the_same_rows():
    report = pd.read_csv(REPORT)
    totals = report.groupby(["model", "horizon", "grouped_by"])["rows"].sum().unstack()
    assert (totals["actual"] == totals["current"]).all()
