"""Tests for GET /api/openaq/stations with OpenAQ mocked (no network)."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from main import app
from services import openaq
from services.openaq import SensorReading

client = TestClient(app)


def reading(station_id, status="live", pm25=200.0, hours_old=1.0, error=None):
    measured = None
    if status != "unavailable":
        measured = (datetime.now(timezone.utc) - timedelta(hours=hours_old)).isoformat()
    return SensorReading(
        station_id=station_id,
        sensor_id=openaq.STATION_SENSORS[station_id]["sensor_id"],
        openaq_name=openaq.STATION_SENSORS[station_id]["openaq_name"],
        pm25=None if status == "unavailable" else pm25,
        measured_at=measured,
        age_hours=None if status == "unavailable" else hours_old,
        status=status,
        error=error,
    )


@pytest.fixture
def fake_openaq(monkeypatch):
    """Replace the OpenAQ fetch; returns a list recording each call."""
    openaq.clear_cache()
    calls = []

    def set_readings(readings):
        def fake_fetch(*args, **kwargs):
            calls.append(1)
            return readings
        monkeypatch.setattr(openaq, "fetch_latest_readings", fake_fetch)

    yield set_readings, calls
    openaq.clear_cache()


def test_response_structure(fake_openaq):
    set_readings, _ = fake_openaq
    set_readings([reading(i) for i in openaq.STATION_SENSORS])

    response = client.get("/api/openaq/stations")
    assert response.status_code == 200
    body = response.json()

    assert body["data_source"] == "OpenAQ"
    assert body["stale_after_hours"] == 48
    assert len(body["stations"]) == 5
    for station in body["stations"]:
        for key in ["id", "name", "lat", "lng", "sensor_id", "source_name",
                    "pm25", "measured_at", "age_hours", "status"]:
            assert key in station


def test_partial_failure_keeps_other_stations(fake_openaq):
    set_readings, _ = fake_openaq
    set_readings([
        reading(1, status="stale", pm25=108.6, hours_old=58),
        reading(2),
        reading(3, status="unavailable", error="OpenAQ request failed: 500"),
        reading(4),
        reading(5),
    ])

    body = client.get("/api/openaq/stations").json()
    by_id = {s["id"]: s for s in body["stations"]}

    assert body["counts"] == {"live": 3, "stale": 1, "unavailable": 1}
    assert by_id[1]["status"] == "stale" and by_id[1]["pm25"] == 108.6
    assert by_id[3]["status"] == "unavailable"
    assert by_id[3]["pm25"] is None and by_id[3]["measured_at"] is None
    assert "500" in by_id[3]["error"]


def test_walled_city_is_labelled_as_a_proxy(fake_openaq):
    set_readings, _ = fake_openaq
    set_readings([reading(i) for i in openaq.STATION_SENSORS])

    body = client.get("/api/openaq/stations").json()
    walled_city = next(s for s in body["stations"] if s["id"] == 5)
    assert walled_city["source_name"] == "Civil Secretariat (Walled City proxy)"


def test_repeated_requests_use_the_cache(fake_openaq):
    set_readings, calls = fake_openaq
    set_readings([reading(i) for i in openaq.STATION_SENSORS])

    for _ in range(5):
        assert client.get("/api/openaq/stations").status_code == 200

    assert len(calls) == 1  # five dashboard refreshes, one OpenAQ fetch


def test_cache_expires(fake_openaq):
    set_readings, calls = fake_openaq
    set_readings([reading(i) for i in openaq.STATION_SENSORS])

    start = datetime.now(timezone.utc)
    openaq.get_cached_readings(now=start)
    openaq.get_cached_readings(now=start + timedelta(seconds=openaq.CACHE_TTL_SECONDS - 1))
    assert len(calls) == 1
    openaq.get_cached_readings(now=start + timedelta(seconds=openaq.CACHE_TTL_SECONDS))
    assert len(calls) == 2


def test_cached_reading_turns_stale_as_it_ages(fake_openaq):
    set_readings, _ = fake_openaq
    set_readings([reading(1, hours_old=47.9)])

    now = datetime.now(timezone.utc)
    fresh, _ = openaq.get_cached_readings(now=now)
    assert fresh[0].status == "live"

    later, _ = openaq.get_cached_readings(now=now + timedelta(minutes=9))
    assert later[0].status == "stale"
    assert later[0].age_hours > 48


def test_existing_stations_endpoint_unchanged():
    body = client.get("/api/stations").json()
    assert body["data_type"] == "database"
    assert len(body["stations"]) == 5
