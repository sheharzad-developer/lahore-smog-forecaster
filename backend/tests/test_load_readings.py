"""load_readings(): the forecast sensor's recent readings from PostgreSQL.

Test rows use sensor ids 999300+ (never real OpenAQ sensors) inside a
transaction that is rolled back, so real data is never touched.
"""

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from database import get_db_connection
from services import la_forecast_service as la

SENSOR = 999300
OTHER_SENSOR = 999301
STATION = 2  # exists in the seeded stations table
UTC = timezone.utc


@pytest.fixture
def conn():
    connection = get_db_connection()
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def insert_hours(conn, sensor_id, last_hour, count, start_value=100.0):
    rows = [(STATION, sensor_id, last_hour - timedelta(hours=count - 1 - i), start_value + i)
            for i in range(count)]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO pm25_readings (station_id, sensor_id, measured_at, pm25) VALUES (%s, %s, %s, %s)",
            rows,
        )


def test_returns_timestamp_and_pm25_oldest_first_in_utc(conn):
    last = datetime(2026, 11, 28, 10, tzinfo=UTC)
    insert_hours(conn, SENSOR, last, 5)

    readings = la.load_readings(conn, sensor_id=SENSOR)

    assert list(readings.columns) == ["timestamp", "pm25"]
    assert readings["timestamp"].is_monotonic_increasing
    assert str(readings["timestamp"].dt.tz) == "UTC"
    assert readings["timestamp"].iloc[-1] == pd.Timestamp(last)
    assert readings["pm25"].tolist() == [100.0, 101.0, 102.0, 103.0, 104.0]


def test_window_ends_at_the_newest_reading(conn):
    last = datetime(2026, 11, 28, 10, tzinfo=UTC)
    insert_hours(conn, SENSOR, last, 300)

    readings = la.load_readings(conn, sensor_id=SENSOR, hours=240)

    assert len(readings) == 240
    assert readings["timestamp"].iloc[-1] == pd.Timestamp(last)
    assert readings["timestamp"].iloc[0] == pd.Timestamp(last - timedelta(hours=239))


def test_old_readings_are_still_returned(conn):
    # The window follows the data, not the clock: the freshness check decides later
    last = datetime(2025, 1, 15, 6, tzinfo=UTC)
    insert_hours(conn, SENSOR, last, 3)

    readings = la.load_readings(conn, sensor_id=SENSOR)
    assert len(readings) == 3


def test_other_sensors_are_excluded(conn):
    last = datetime(2026, 11, 28, 10, tzinfo=UTC)
    insert_hours(conn, SENSOR, last, 3, start_value=50.0)
    insert_hours(conn, OTHER_SENSOR, last, 3, start_value=500.0)

    readings = la.load_readings(conn, sensor_id=SENSOR)
    assert readings["pm25"].tolist() == [50.0, 51.0, 52.0]


def test_no_readings_gives_an_empty_frame(conn):
    readings = la.load_readings(conn, sensor_id=SENSOR)
    assert readings.empty
    assert list(readings.columns) == ["timestamp", "pm25"]


def test_default_sensor_is_the_forecast_models_sensor(conn, monkeypatch):
    seen = {}
    real_execute = conn.execute

    def spy(query, params=None):
        seen.update(params or {})
        return real_execute(query, params)

    monkeypatch.setattr(conn, "execute", spy)
    la.load_readings(conn)
    assert seen["sensor_id"] == la.METADATA["sensor"]["sensor_id"] == 13154528
