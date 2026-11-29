"""Tests for provider / instrument / reference-monitor metadata (change 3)."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from main import app
from services import openaq
from services.openaq import SensorReading, details_for_sensor, sensor_details

client = TestClient(app)
DETAIL_KEYS = {"provider", "owner", "instrument", "is_reference_monitor"}


def test_sensor_mappings_are_unchanged():
    # Adding metadata must never change which sensor feeds which station
    assert {k: (v["sensor_id"], v.get("proxy_for")) for k, v in openaq.STATION_SENSORS.items()} == {
        1: (14671539, "Gulberg III"),
        2: (13154528, None),
        3: (14671552, None),
        4: (13192746, None),
        5: (13153587, "Walled City"),
    }


def test_every_sensor_has_complete_details():
    for info in openaq.STATION_SENSORS.values():
        details = sensor_details(info)
        assert details["provider"] in {"AirGradient", "Hawanama"}
        assert details["instrument"] and details["owner"]
        assert details["is_reference_monitor"] is False  # none are reference-grade


def test_networks_match_openaq_metadata():
    by_station = {k: v["provider"] for k, v in openaq.STATION_SENSORS.items()}
    assert by_station == {1: "Hawanama", 2: "AirGradient", 3: "Hawanama",
                          4: "AirGradient", 5: "AirGradient"}


def test_unknown_sensor_gives_empty_details():
    assert details_for_sensor(999999) == dict.fromkeys(DETAIL_KEYS)
    assert sensor_details(None) == dict.fromkeys(DETAIL_KEYS)


# ---------- endpoints: new fields added, old fields kept ----------

@pytest.fixture
def fake_openaq(monkeypatch):
    openaq.clear_cache()
    now = datetime.now(timezone.utc)
    readings = [
        SensorReading(sid, info["sensor_id"], info["openaq_name"], 100.0,
                      (now - timedelta(hours=1)).isoformat(), 1.0, "live")
        for sid, info in openaq.STATION_SENSORS.items()
    ]
    monkeypatch.setattr(openaq, "fetch_latest_readings", lambda *a, **k: readings)
    yield
    openaq.clear_cache()


def test_openaq_stations_endpoint_includes_details(fake_openaq):
    stations = client.get("/api/openaq/stations").json()["stations"]
    for station in stations:
        assert DETAIL_KEYS <= set(station)
        # existing fields are still there
        assert {"id", "name", "pm25", "status", "source_name", "measured_at"} <= set(station)
    walled_city = next(s for s in stations if s["id"] == 5)
    assert walled_city["provider"] == "AirGradient"
    assert walled_city["is_reference_monitor"] is False


def test_history_and_station_list_include_details():
    history = client.get("/api/readings/history/weekly?station_id=3").json()
    assert history["station"]["provider"] == "Hawanama"
    assert history["station"]["instrument"] == "AirVisual"
    assert "source_name" in history["station"]  # existing field kept

    stations = client.get("/api/readings/stations").json()["stations"]
    assert all(DETAIL_KEYS <= set(s) for s in stations)
    assert all("readings" in s for s in stations)  # existing field kept
