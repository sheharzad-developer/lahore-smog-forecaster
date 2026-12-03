"""Tests for /api/forecast, /api/readings/daily and /api/sensor-summary.

The endpoints read recent readings from PostgreSQL; here the readings are
supplied from a temporary file instead (no database or network needed).
"""

from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main
from main import app
from services import la_forecast_service

client = TestClient(app)
RAW = Path(__file__).resolve().parents[2] / "ml" / "data" / "raw" / "learning_alliance_pm25.csv"


def recent_readings(latest_age_hours=1.0, hours=240):
    """Real Learning Alliance readings, shifted so the latest is recent."""
    raw = pd.read_csv(RAW).tail(hours).copy()
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    target_latest = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=latest_age_hours)).floor("h")
    raw["timestamp"] += target_latest - raw["timestamp"].max()
    return raw


@pytest.fixture
def latest_file(tmp_path, monkeypatch):
    """Readings written to this file are what the endpoints receive.

    No file = the sensor has no readings in the database.
    """
    path = tmp_path / "latest.csv"

    def readings_from_file():
        if not path.exists():
            return pd.DataFrame(columns=["timestamp", "pm25"])
        return pd.read_csv(path)

    monkeypatch.setattr(main, "forecast_sensor_readings", readings_from_file)
    return path


pytestmark = pytest.mark.skipif(not RAW.exists(), reason="Learning Alliance data not collected")


def test_forecast_response_structure(latest_file):
    recent_readings().to_csv(latest_file, index=False)

    response = client.get("/api/forecast")
    assert response.status_code == 200
    body = response.json()

    for key in ["station", "sensor_id", "latest_reading", "current_pm25", "unit",
                "forecasts", "horizons", "data_source", "model", "model_version"]:
        assert key in body

    assert set(body["forecasts"]) == {"24h", "48h", "72h"}
    assert [h["horizon_hours"] for h in body["horizons"]] == [24, 48, 72]

    latest = pd.Timestamp(body["latest_reading"])
    for horizon in body["horizons"]:
        expected_time = latest + pd.Timedelta(hours=horizon["horizon_hours"])
        assert pd.Timestamp(horizon["forecast_time"]) == expected_time


def test_unavailable_horizons_return_null_not_a_number(latest_file):
    recent_readings().to_csv(latest_file, index=False)
    body = client.get("/api/forecast").json()

    for horizon in body["horizons"]:
        key = f"{horizon['horizon_hours']}h"
        if horizon["available"]:
            assert isinstance(horizon["pm25"], float) and horizon["pm25"] >= 0
            assert body["forecasts"][key] == horizon["pm25"]
        else:
            assert horizon["pm25"] is None
            assert body["forecasts"][key] is None
            assert horizon["reason"]


def test_stale_data_returns_503(latest_file):
    recent_readings(latest_age_hours=8).to_csv(latest_file, index=False)

    response = client.get("/api/forecast")
    assert response.status_code == 503
    assert "stale" in response.json()["detail"]


def test_no_readings_returns_503(latest_file):
    response = client.get("/api/forecast")
    assert response.status_code == 503
    assert response.json()["detail"] == "Latest air quality data is unavailable."


def test_negative_reading_returns_503(latest_file):
    readings = recent_readings()
    readings.loc[readings.index[-1], "pm25"] = -5
    readings.to_csv(latest_file, index=False)

    response = client.get("/api/forecast")
    assert response.status_code == 503
    assert "negative" in response.json()["detail"]


def test_too_little_history_returns_503(latest_file):
    recent_readings(hours=10).to_csv(latest_file, index=False)

    response = client.get("/api/forecast")
    assert response.status_code == 503
    assert "Not enough recent history" in response.json()["detail"]


# ---------- /api/readings/daily ----------

def test_daily_readings_are_real_daily_means(latest_file):
    readings = recent_readings(hours=240)
    readings.to_csv(latest_file, index=False)

    response = client.get("/api/readings/daily?days=7")
    assert response.status_code == 200
    body = response.json()
    assert len(body["days"]) == 7

    local = readings.set_index("timestamp")["pm25"].tz_convert("Asia/Karachi")
    for day in body["days"]:
        values = local[local.index.strftime("%Y-%m-%d") == day["date"]]
        assert day["hours"] == len(values)
        if len(values):
            assert day["pm25"] == pytest.approx(round(values.mean(), 1))
        else:
            assert day["pm25"] is None


def test_daily_readings_rejects_bad_range(latest_file):
    recent_readings().to_csv(latest_file, index=False)
    assert client.get("/api/readings/daily?days=0").status_code == 400
    assert client.get("/api/readings/daily?days=30").status_code == 400


def test_daily_readings_no_readings_returns_503(latest_file):
    assert client.get("/api/readings/daily").status_code == 503


# ---------- /api/sensor-summary ----------

def test_sensor_summary_matches_raw_readings(latest_file):
    readings = recent_readings(hours=240)
    readings.to_csv(latest_file, index=False)

    response = client.get("/api/sensor-summary")
    assert response.status_code == 200
    body = response.json()

    series = readings.set_index("timestamp")["pm25"]
    latest = series.index.max()
    last_24h = series[series.index > latest - pd.Timedelta(hours=24)]
    last_7d = series[series.index > latest - pd.Timedelta(days=7)]

    assert body["current_pm25"] == pytest.approx(round(series.iloc[-1], 1))
    assert body["average_24h"] == pytest.approx(round(last_24h.mean(), 1))
    assert body["hours_reported_24h"] == len(last_24h)
    assert body["peak_7d"] == pytest.approx(round(last_7d.max(), 1))
    assert body["average_7d"] == pytest.approx(round(last_7d.mean(), 1))
    assert body["latest_age_hours"] == pytest.approx(1.0, abs=1.0)


def test_sensor_summary_works_with_stale_data(latest_file):
    # Unlike forecasts, past readings can still be summarised
    recent_readings(latest_age_hours=20).to_csv(latest_file, index=False)
    body = client.get("/api/sensor-summary").json()
    assert body["latest_age_hours"] > 19


def test_sensor_summary_no_readings_returns_503(latest_file):
    assert client.get("/api/sensor-summary").status_code == 503


def test_original_summary_endpoint_unchanged():
    body = client.get("/api/summary").json()
    assert set(body) == {"data_type", "total_stations", "online_stations",
                         "offline_stations", "average_pm25"}


# ---------- sensor details (provider / instrument / reference monitor) ----------

def test_learning_alliance_endpoints_include_sensor_details(latest_file):
    recent_readings().to_csv(latest_file, index=False)
    for path in ["/api/forecast", "/api/sensor-summary", "/api/readings/daily"]:
        body = client.get(path).json()
        assert body["provider"] == "AirGradient", path
        assert body["instrument"] == "AirGradient Open Air Generation 1 (O-1PST)", path
        assert body["is_reference_monitor"] is False, path
        assert body["sensor_id"] == 13154528, path  # existing field kept
