"""Tests for storing and aggregating real PM2.5 history.

Database tests use a temporary station inside a transaction that is
rolled back, so the real data is never touched.
"""

from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from database import get_db_connection
from main import app
from services import readings_history as rh

client = TestClient(app)
UTC = timezone.utc


# ---------- fetching from OpenAQ (mocked) ----------

def hours_payload(items, units="\u00b5g/m\u00b3"):
    # Same shape as a real OpenAQ /sensors/{id}/hours response
    return {"results": [
        {"value": value, "parameter": {"name": "pm25", "units": units},
         "period": {"datetimeFrom": {"utc": hour}}}
        for hour, value in items
    ]}


def test_fetch_hours_pages_and_skips_bad_values(monkeypatch):
    monkeypatch.setattr(rh, "PAGE_LIMIT", 2)
    pages = {
        1: hours_payload([("2026-11-28T10:00:00Z", 100.5), ("2026-11-28T11:00:00Z", None)]),
        2: hours_payload([("2026-11-28T12:00:00Z", -3), ("2026-11-28T13:00:00Z", 80)]),
        3: hours_payload([]),
    }

    def handler(request):
        return httpx.Response(200, json=pages[int(request.url.params["page"])])

    mock = httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler))
    rows = rh.fetch_hours(mock, 1, datetime(2026, 11, 28, tzinfo=UTC),
                          datetime(2026, 11, 29, tzinfo=UTC), delay=0)

    assert rows == [
        (datetime(2026, 11, 28, 10, tzinfo=UTC), 100.5),
        (datetime(2026, 11, 28, 13, tzinfo=UTC), 80.0),
    ]


def test_collect_reports_failures_without_stopping(monkeypatch):
    class FakeConn:
        def rollback(self):
            pass

    def fake_fetch(client, sensor_id, start, end, delay, rejected=None):
        if sensor_id == 20:
            raise httpx.HTTPError("boom")
        return [(datetime(2026, 11, 28, tzinfo=UTC), 50.0)]

    monkeypatch.setattr(rh, "fetch_hours", fake_fetch)
    monkeypatch.setattr(rh, "store_readings", lambda conn, s, sensor, rows: len(rows))

    summary = rh.collect(FakeConn(), None, datetime(2026, 11, 27, tzinfo=UTC),
                         station_sensors={1: {"sensor_id": 10}, 2: {"sensor_id": 20},
                                          3: {"sensor_id": 30}}, delay=0)

    assert [row["added"] for row in summary] == [1, 0, 1]
    assert summary[1]["error"] == "boom"


# ---------- database: storing and aggregating ----------

@pytest.fixture
def conn_with_station():
    """A connection with a temporary station; everything is rolled back."""
    conn = get_db_connection()
    conn.commit = lambda: None  # keep store_readings inside the test transaction
    station_id = conn.execute(
        "INSERT INTO stations (name, neighbourhood, pm25, status, lat, lng) "
        "VALUES ('TEST station', 'Test', 0, 'Online', 31.5, 74.3) RETURNING id"
    ).fetchone()[0]
    try:
        yield conn, station_id
    finally:
        conn.rollback()
        conn.close()


def test_store_readings_skips_hours_already_stored(conn_with_station):
    conn, station_id = conn_with_station
    rows = [(datetime(2026, 11, 28, 10, tzinfo=UTC), 100.0),
            (datetime(2026, 11, 28, 11, tzinfo=UTC), 110.0)]

    assert rh.store_readings(conn, station_id, 999001, rows) == 2
    assert rh.store_readings(conn, station_id, 999001, rows) == 0
    assert rh.store_readings(conn, station_id, 999001, rows + [
        (datetime(2026, 11, 28, 12, tzinfo=UTC), 120.0)]) == 1


def test_weekly_history_uses_lahore_days_and_marks_gaps(conn_with_station):
    conn, station_id = conn_with_station
    # Lahore is UTC+5: 18:00 UTC is 23:00 on Nov 27, 19:00 UTC is 00:00 on Nov 28
    rh.store_readings(conn, station_id, 999002, [
        (datetime(2026, 11, 27, 18, tzinfo=UTC), 100.0),  # Fri 27 Nov (local)
        (datetime(2026, 11, 27, 19, tzinfo=UTC), 200.0),  # Sat 28 Nov (local)
        (datetime(2026, 11, 28, 5, tzinfo=UTC), 300.0),   # Sat 28 Nov (local)
    ])

    now = datetime(2026, 11, 28, 12, tzinfo=UTC)  # Sat 28 Nov, 17:00 Lahore
    result = rh.history(conn, station_id, "weekly", sensor_id=999002, now=now)
    points = {p["start"]: p for p in result["points"]}

    assert len(result["points"]) == 7
    assert result["points"][-1]["start"] == "2026-11-28"
    assert points["2026-11-27"]["pm25"] == 100.0 and points["2026-11-27"]["hours"] == 1
    assert points["2026-11-28"]["pm25"] == 250.0 and points["2026-11-28"]["hours"] == 2
    assert points["2026-11-28"]["max"] == 300.0 and points["2026-11-28"]["min"] == 200.0
    assert points["2026-11-25"]["pm25"] is None and points["2026-11-25"]["hours"] == 0
    assert result["stats"] == {"average": 200.0, "max": 300.0, "min": 100.0, "hours": 3}


def test_yearly_history_has_12_months_with_correct_expected_hours(conn_with_station):
    conn, station_id = conn_with_station
    rh.store_readings(conn, station_id, 999003, [
        (datetime(2026, 2, 10, 12, tzinfo=UTC), 40.0),
        (datetime(2026, 2, 11, 12, tzinfo=UTC), 60.0),
    ])

    result = rh.history(conn, station_id, "yearly", sensor_id=999003, now=datetime(2026, 11, 28, tzinfo=UTC))
    months = {p["start"]: p for p in result["points"]}

    assert [p["start"] for p in result["points"]][0] == "2025-12-01"
    assert [p["start"] for p in result["points"]][-1] == "2026-11-01"
    assert months["2026-02-01"]["pm25"] == 50.0
    assert months["2026-02-01"]["expected_hours"] == 28 * 24
    assert months["2025-12-01"]["expected_hours"] == 31 * 24


def test_readings_after_now_are_ignored(conn_with_station):
    conn, station_id = conn_with_station
    rh.store_readings(conn, station_id, 999004, [
        (datetime(2026, 11, 28, 6, tzinfo=UTC), 100.0),
        (datetime(2026, 11, 28, 20, tzinfo=UTC), 900.0),  # after "now"
    ])
    result = rh.history(conn, station_id, "weekly", sensor_id=999004, now=datetime(2026, 11, 28, 12, tzinfo=UTC))
    assert result["stats"]["max"] == 100.0


# ---------- endpoints ----------

def test_history_endpoint_structure_with_real_data():
    response = client.get("/api/readings/history/weekly?station_id=2")
    assert response.status_code == 200
    body = response.json()
    assert body["data_source"] == "OpenAQ"
    assert body["station"]["id"] == 2
    assert len(body["points"]) == 7
    for point in body["points"]:
        assert set(point) == {"label", "start", "pm25", "max", "min", "hours", "expected_hours"}


def test_history_endpoint_rejects_bad_input():
    assert client.get("/api/readings/history/daily").status_code == 400
    assert client.get("/api/readings/history/weekly?station_id=99999").status_code == 404


def test_readings_stations_endpoint():
    stations = client.get("/api/readings/stations").json()["stations"]
    assert len(stations) == 5
    assert all("readings" in s and "source_name" in s for s in stations)


def test_old_history_endpoint_unchanged():
    body = client.get("/api/history/weekly").json()
    assert body["data_type"] == "database" and body["count"] == 7


def test_history_only_includes_the_requested_sensor(conn_with_station):
    # A station that switched sensors keeps both sets of rows; history
    # must show only the sensor asked for, never a blend of the two.
    conn, station_id = conn_with_station
    hour = datetime(2026, 11, 28, 6, tzinfo=UTC)
    rh.store_readings(conn, station_id, 999005, [(hour, 100.0)])  # old sensor
    rh.store_readings(conn, station_id, 999006, [(hour, 300.0)])  # new sensor

    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    new = rh.history(conn, station_id, "weekly", sensor_id=999006, now=now)
    old = rh.history(conn, station_id, "weekly", sensor_id=999005, now=now)

    assert new["stats"] == {"average": 300.0, "max": 300.0, "min": 300.0, "hours": 1}
    assert old["stats"]["average"] == 100.0

def test_history_does_not_mix_different_sensors(conn_with_station):
    conn, station_id = conn_with_station

    # Test-only sensor ids. Real ids (e.g. 13238783 Gulberg III, 14671539
    # CERP Office) already have stored readings for these hours, so
    # UNIQUE (sensor_id, measured_at) would silently skip the inserts.
    old_sensor, new_sensor = 999007, 999008

    assert rh.store_readings(conn, station_id, old_sensor, [
        (datetime(2026, 11, 28, 10, tzinfo=UTC), 80.0),
    ]) == 1

    assert rh.store_readings(conn, station_id, new_sensor, [
        (datetime(2026, 11, 28, 10, tzinfo=UTC), 200.0),
    ]) == 1

    now = datetime(2026, 11, 28, 12, tzinfo=UTC)

    result = rh.history(conn, station_id, "weekly", sensor_id=new_sensor, now=now)
    assert result["stats"]["average"] == 200.0
    assert result["stats"]["hours"] == 1

    old = rh.history(conn, station_id, "weekly", sensor_id=old_sensor, now=now)
    assert old["stats"]["average"] == 80.0
    assert old["stats"]["hours"] == 1