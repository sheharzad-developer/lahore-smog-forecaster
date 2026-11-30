"""Tests for the pm25_readings table rules.

Every test runs inside a transaction that is rolled back, so nothing is
left in the database.
"""

import psycopg
import pytest

from app.database.init_db import CREATE_READINGS_TABLE
from database import get_db_connection

# Test-only sensor ids (999100+) never clash with real OpenAQ data
TIME = "2026-11-28 10:00:00+00"


@pytest.fixture
def conn():
    connection = get_db_connection()
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def insert(conn, station_id=2, sensor_id=999100, measured_at=TIME, pm25=150.5):
    conn.execute(
        """
        INSERT INTO pm25_readings (station_id, sensor_id, measured_at, pm25)
        VALUES (%s, %s, %s, %s)
        """,
        (station_id, sensor_id, measured_at, pm25),
    )


def test_insert_keeps_decimals_and_fills_defaults(conn):
    insert(conn, pm25=150.5)
    pm25, source, fetched_at = conn.execute(
        "SELECT pm25, source, fetched_at FROM pm25_readings "
        "WHERE sensor_id = 999100 AND measured_at = %s", (TIME,)
    ).fetchone()
    assert pm25 == pytest.approx(150.5)
    assert source == "OpenAQ"
    assert fetched_at is not None


def test_same_sensor_and_hour_cannot_be_stored_twice(conn):
    insert(conn)
    with pytest.raises(psycopg.errors.UniqueViolation):
        insert(conn, pm25=999)


def test_duplicate_can_be_skipped_with_on_conflict(conn):
    insert(conn, pm25=150.5)
    conn.execute(
        """
        INSERT INTO pm25_readings (station_id, sensor_id, measured_at, pm25)
        VALUES (2, 999100, %s, 999)
        ON CONFLICT (sensor_id, measured_at) DO NOTHING
        """,
        (TIME,),
    )
    rows = conn.execute(
        "SELECT pm25 FROM pm25_readings WHERE sensor_id = 999100 AND measured_at = %s",
        (TIME,),
    ).fetchall()
    assert len(rows) == 1 and rows[0][0] == pytest.approx(150.5)


def test_different_hours_and_sensors_are_allowed(conn):
    insert(conn, measured_at="2026-11-28 10:00:00+00")
    insert(conn, measured_at="2026-11-28 11:00:00+00")
    insert(conn, station_id=4, sensor_id=999101, measured_at="2026-11-28 10:00:00+00")


def test_negative_pm25_is_rejected(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        insert(conn, pm25=-1)


def test_unknown_station_is_rejected(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert(conn, station_id=9999)


def test_timestamps_are_stored_in_utc(conn):
    # 15:00 in Lahore (UTC+5) is 10:00 UTC: the same hour, not a new one
    insert(conn, measured_at="2026-11-28 15:00:00+05")
    with pytest.raises(psycopg.errors.UniqueViolation):
        insert(conn, measured_at="2026-11-28 10:00:00+00")


def test_creating_the_table_again_is_harmless(conn):
    conn.execute(CREATE_READINGS_TABLE)  # IF NOT EXISTS: no error, no change
