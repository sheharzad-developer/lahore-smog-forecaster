"""Data freshness and collection status (/api/status).

build_status() is tested with hand-made readings; load_status() against
PostgreSQL with test sensor ids 999400+ inside a rolled-back transaction,
so real data is never touched.
"""

from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

import main
from database import get_db_connection
from services import data_status

UTC = timezone.utc
NOW = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
SENSOR = {"station_id": 2, "sensor_id": 999400, "name": "Test sensor"}
OTHER = {"station_id": 2, "sensor_id": 999401, "name": "Other test sensor"}


def hours_back(latest, count, skip=()):
    """`count` consecutive hours ending at `latest`, minus any in `skip`."""
    hours = {latest - timedelta(hours=i) for i in range(count)}
    return hours - set(skip)


# ---------- freshness labels ----------

@pytest.mark.parametrize("age, label", [
    (None, "no_data"), (0.5, "fresh"), (6.0, "fresh"),
    (6.1, "delayed"), (12.0, "delayed"), (12.1, "stale"), (200, "stale"),
])
def test_freshness_thresholds(age, label):
    assert data_status.freshness(age) == label


def test_fresh_limit_is_the_same_as_the_forecast_limit():
    from services.prediction_service import MAX_DATA_AGE_HOURS
    assert data_status.FRESH_HOURS == MAX_DATA_AGE_HOURS


# ---------- missing hours ----------

def test_no_missing_hours_when_every_hour_is_stored():
    latest = datetime(2026, 12, 3, 8, tzinfo=UTC)
    stored = hours_back(latest, 200)
    assert data_status.missing_hours(stored, latest, timedelta(hours=24), NOW) == 0


def test_gaps_are_counted():
    latest = datetime(2026, 12, 3, 8, tzinfo=UTC)
    gaps = {latest - timedelta(hours=3), latest - timedelta(hours=10)}
    stored = hours_back(latest, 200, skip=gaps)
    assert data_status.missing_hours(stored, latest, timedelta(hours=24), NOW) == 2


def test_hours_not_yet_published_are_not_missing():
    # Newest reading 2.5 h ago (OpenAQ's normal delay): the hours after it don't count
    latest = datetime(2026, 12, 3, 8, tzinfo=UTC)
    stored = hours_back(latest, 24)
    assert data_status.missing_hours(stored, latest, timedelta(hours=24), NOW) == 0


def test_a_sensor_with_no_readings_misses_the_whole_window():
    assert data_status.missing_hours(set(), None, timedelta(hours=24), NOW) == 24


# ---------- build_status ----------

def test_all_fresh_sensors_are_ok():
    latest = datetime(2026, 12, 3, 8, tzinfo=UTC)
    status = data_status.build_status(
        [SENSOR], {999400: latest}, {999400: hours_back(latest, 168)},
        NOW - timedelta(minutes=10), NOW)

    assert status["overall"] == "ok"
    row = status["sensors"][0]
    assert row["status"] == "fresh"
    assert row["age_hours"] == 2.5
    assert row["latest_reading"] == "2026-12-03T08:00:00+00:00"
    assert row["missing_hours"] == {"24h": 0, "7d": 0}
    assert status["collector"]["hours_since_last_new_reading"] == 0.2


def test_one_stale_sensor_makes_the_status_degraded():
    fresh = datetime(2026, 12, 3, 8, tzinfo=UTC)
    old = NOW - timedelta(hours=30)
    status = data_status.build_status(
        [SENSOR, OTHER], {999400: fresh, 999401: old}, {}, NOW, NOW)

    assert status["overall"] == "degraded"
    assert [s["status"] for s in status["sensors"]] == ["fresh", "stale"]


def test_nothing_current_means_stale_overall():
    old = NOW - timedelta(hours=30)
    status = data_status.build_status([SENSOR], {999400: old}, {}, old, NOW)

    assert status["overall"] == "stale"
    assert status["collector"]["hours_since_last_new_reading"] == 30.0


def test_empty_database_reports_no_data_and_never_invents_a_time():
    status = data_status.build_status([SENSOR], {}, {}, None, NOW)

    assert status["overall"] == "stale"
    row = status["sensors"][0]
    assert row["status"] == "no_data"
    assert row["latest_reading"] is None and row["age_hours"] is None
    assert status["collector"] == {"last_new_reading_stored_at": None,
                                   "hours_since_last_new_reading": None}


def test_forecast_sensor_is_marked():
    forecast = {"station_id": 2, "sensor_id": data_status.FORECAST_SENSOR_ID, "name": "LA"}
    status = data_status.build_status([forecast, SENSOR], {}, {}, None, NOW)
    assert [s["used_by_forecast"] for s in status["sensors"]] == [True, False]


def test_active_sensors_are_the_dashboard_sensors():
    ids = {s["sensor_id"] for s in data_status.active_sensors()}
    assert data_status.FORECAST_SENSOR_ID in ids
    assert 13238783 not in ids  # the replaced Gulberg sensor is not monitored


# ---------- load_status against PostgreSQL ----------

@pytest.fixture
def conn():
    connection = get_db_connection()
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def test_load_status_reads_latest_gaps_and_collection_time(conn):
    latest = datetime(2026, 12, 3, 8, tzinfo=UTC)
    stored_at = datetime(2026, 12, 3, 10, 20, tzinfo=UTC)
    gap = latest - timedelta(hours=5)
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO pm25_readings (station_id, sensor_id, measured_at, pm25, fetched_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            [(2, 999400, hour, 100.0, stored_at) for hour in hours_back(latest, 48, skip={gap})],
        )

    status = data_status.load_status(conn, sensors=[SENSOR, OTHER], now=NOW)

    row, empty = status["sensors"]
    assert row["latest_reading"] == "2026-12-03T08:00:00+00:00"
    assert row["status"] == "fresh"
    assert row["missing_hours"]["24h"] == 1
    assert empty["status"] == "no_data"
    assert status["overall"] == "degraded"
    assert status["collector"]["last_new_reading_stored_at"] == "2026-12-03T10:20:00+00:00"


# ---------- the endpoint ----------

client = TestClient(main.app)


def test_status_endpoint_returns_the_status(monkeypatch):
    monkeypatch.setattr(main.data_status, "load_status",
                        lambda connection: {"overall": "ok", "sensors": []})
    response = client.get("/api/status")
    assert response.status_code == 200
    assert response.json() == {"overall": "ok", "sensors": []}


def test_status_endpoint_returns_503_when_the_database_is_down(monkeypatch):
    def unreachable():
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(main, "get_db_connection", unreachable)
    response = client.get("/api/status")
    assert response.status_code == 503
