"""Tests for Learning Alliance feature, target and split construction."""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from la_features import BASE_FEATURES, EXTENDED_FEATURES, build_features, hourly_series

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "ml" / "data" / "processed"
MODELS = ROOT / "ml" / "models"


def make_readings(hours=200, start="2026-01-01 00:00", drop=(), values=None):
    """Hourly readings with value = hour index (easy to reason about)."""
    times = pd.date_range(start, periods=hours, freq="h", tz="UTC")
    pm25 = values if values is not None else np.arange(hours, dtype=float)
    df = pd.DataFrame({"timestamp": times, "pm25": pm25})
    return df.drop(index=list(drop)).reset_index(drop=True)


def row_at(features, hour_index, start="2026-01-01 00:00"):
    ts = pd.Timestamp(start, tz="UTC") + pd.Timedelta(hours=hour_index)
    return features.set_index("timestamp").loc[ts]


# ---------- lags and missing timestamps ----------

def test_lags_use_exact_timestamps():
    row = row_at(build_features(make_readings()), 100)
    assert row["pm25_lag_1"] == 99
    assert row["pm25_lag_3"] == 97
    assert row["pm25_lag_6"] == 94
    assert row["pm25_lag_24"] == 76


def test_missing_hour_gives_missing_lag_not_previous_row():
    # Hour 99 is missing: a row shift would wrongly return hour 98
    row = row_at(build_features(make_readings(drop=[99])), 100)
    assert np.isnan(row["pm25_lag_1"])
    assert row["pm25_lag_3"] == 97


def test_missing_hours_are_not_invented_as_rows():
    features = build_features(make_readings(drop=[50, 51]))
    assert len(features) == 198


# ---------- rolling windows ----------

def test_rolling_mean_uses_previous_hours_only():
    row = row_at(build_features(make_readings()), 100)
    assert row["pm25_rolling_3h"] == pytest.approx(np.mean([97, 98, 99]))
    assert row["pm25_rolling_24h"] == pytest.approx(np.mean(range(76, 100)))


def test_rolling_mean_ignores_current_value():
    values = np.arange(200, dtype=float)
    values[100] = 10_000  # a huge current reading
    row = row_at(build_features(make_readings(values=values)), 100)
    assert row["pm25_rolling_3h"] == pytest.approx(np.mean([97, 98, 99]))


def test_incomplete_short_window_is_missing():
    row = row_at(build_features(make_readings(drop=[90])), 100)
    assert np.isnan(row["pm25_rolling_24h"])
    assert row["pm25_rolling_3h"] == pytest.approx(np.mean([97, 98, 99]))


# ---------- targets and leakage ----------

def test_future_targets_use_exact_timestamps():
    row = row_at(build_features(make_readings()), 100)
    assert row["pm25_future_24h"] == 124
    assert row["pm25_future_48h"] == 148
    assert row["pm25_future_72h"] == 172


def test_missing_future_hour_gives_missing_target():
    row = row_at(build_features(make_readings(drop=[124])), 100)
    assert np.isnan(row["pm25_future_24h"])


def test_features_do_not_depend_on_future_data():
    full = build_features(make_readings())
    truncated = build_features(make_readings(hours=101))  # data ends at hour 100
    a, b = row_at(full, 100), row_at(truncated, 100)
    for column in EXTENDED_FEATURES:
        assert a[column] == pytest.approx(b[column], nan_ok=True), column


# ---------- input validation ----------

@pytest.mark.parametrize("bad, message", [
    (pd.DataFrame({"timestamp": ["2026-01-01 00:00"], "pm25": [-1.0]}), "negative"),
    (pd.DataFrame({"timestamp": ["2026-01-01 00:00"], "pm25": ["abc"]}), "invalid"),
    (pd.DataFrame({"timestamp": ["2026-01-01 00:00"] * 2, "pm25": [1.0, 2.0]}), "Duplicate"),
    (pd.DataFrame({"timestamp": ["2026-01-01 00:30"], "pm25": [1.0]}), "on the hour"),
    (pd.DataFrame({"time": ["2026-01-01 00:00"], "pm25": [1.0]}), "columns"),
])
def test_invalid_readings_are_rejected(bad, message):
    with pytest.raises(ValueError, match=message):
        hourly_series(bad)


def test_local_time_features_use_lahore_time():
    # 19:00 UTC = 00:00 in Lahore (UTC+5)
    readings = make_readings(hours=1, start="2026-01-01 19:00")
    row = build_features(readings).iloc[0]
    assert row["hour_sin"] == pytest.approx(0.0)
    assert row["hour_cos"] == pytest.approx(1.0)


# ---------- real split files (skipped if not generated) ----------

def load_split(name):
    path = PROCESSED / f"learning_alliance_{name}.csv"
    if not path.exists():
        pytest.skip(f"{path.name} not generated")
    return pd.read_csv(path, parse_dates=["timestamp"])


@pytest.mark.parametrize("horizon", [24, 48, 72])
def test_split_targets_never_cross_into_the_next_split(horizon):
    train, validation, test = (load_split(n) for n in ["train", "validation", "test"])
    target = f"pm25_future_{horizon}h"
    for earlier, later in [(train, validation), (validation, test)]:
        last_target_time = (
            earlier.dropna(subset=[target])["timestamp"].max() + pd.Timedelta(hours=horizon)
        )
        assert last_target_time < later["timestamp"].min()


def test_splits_are_chronological_and_disjoint():
    train, validation, test = (load_split(n) for n in ["train", "validation", "test"])
    assert train["timestamp"].max() < validation["timestamp"].min()
    assert validation["timestamp"].max() < test["timestamp"].min()


# ---------- saved models ----------

def test_model_feature_order_matches_training():
    metadata_path = MODELS / "learning_alliance_v2_metadata.json"
    if not metadata_path.exists():
        pytest.skip("v2 models not trained")
    metadata = json.loads(metadata_path.read_text())
    assert metadata["features"] == EXTENDED_FEATURES
    # The metadata is in Git but the .pkl files are not (e.g. on CI)
    if not all((MODELS / info["model_file"]).exists() for info in metadata["horizons"].values()):
        pytest.skip("trained .pkl model files not present")
    for info in metadata["horizons"].values():
        model = joblib.load(MODELS / info["model_file"])
        assert list(model.feature_names_in_) == EXTENDED_FEATURES
