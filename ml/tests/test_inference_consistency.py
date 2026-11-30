"""The API's live feature code must match the training feature code."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from la_features import BASE_FEATURES, build_features

RAW = Path(__file__).resolve().parents[2] / "ml" / "data" / "raw" / "learning_alliance_pm25.csv"


@pytest.fixture
def service(monkeypatch):
    from services import prediction_service

    # Historical data is old by definition; freshness is tested separately
    monkeypatch.setattr(prediction_service, "validate_data_freshness", lambda *a, **k: None)
    return prediction_service


@pytest.mark.skipif(not RAW.exists(), reason="Learning Alliance data not collected")
def test_backend_features_match_training_features(service):
    raw = pd.read_csv(RAW)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    training = build_features(raw).dropna(subset=BASE_FEATURES).set_index("timestamp")

    # Check a spread of real timestamps across seasons
    for ts in training.index[:: len(training) // 25]:
        history = raw[raw["timestamp"] <= ts]
        live, latest = service.prepare_latest_features(history)

        assert latest == ts
        expected = training.loc[ts, BASE_FEATURES].to_numpy(dtype=float)
        assert np.allclose(live[BASE_FEATURES].iloc[0].to_numpy(dtype=float), expected), ts


def test_stale_readings_are_rejected():
    from services import prediction_service

    old = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=prediction_service.MAX_DATA_AGE_HOURS + 1)
    with pytest.raises(ValueError, match="stale"):
        prediction_service.validate_data_freshness(old)


def test_fresh_readings_are_accepted():
    from services import prediction_service

    prediction_service.validate_data_freshness(
        pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=1)
    )
