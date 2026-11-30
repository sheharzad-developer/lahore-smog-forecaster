"""Tests for services/openaq.py using a mocked OpenAQ API (no network)."""

from datetime import datetime, timezone

import httpx

from services.openaq import STALE_AFTER_HOURS, fetch_latest_readings, parse_latest

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def sensor_payload(value, measured_utc, units="\u00b5g/m\u00b3"):
    # Same shape as a real OpenAQ /sensors/{id} response
    return {"results": [{
        "parameter": {"name": "pm25", "units": units},
        "latest": {"value": value, "datetime": {"utc": measured_utc}},
    }]}


def mock_client(responses):
    """responses: sensor_id -> (status_code, json body)."""
    def handler(request):
        sensor_id = int(request.url.path.rstrip("/").split("/")[-1])
        status, body = responses[sensor_id]
        return httpx.Response(status, json=body)

    return httpx.Client(base_url="https://api.openaq.org/v3",
                        transport=httpx.MockTransport(handler))


def test_recent_reading_is_live_and_keeps_its_timestamp():
    reading = parse_latest(1, 100, "Test", sensor_payload(150.25, "2026-11-28T10:00:00Z"), NOW)
    assert reading.status == "live"
    assert reading.pm25 == 150.2
    assert reading.measured_at == "2026-11-28T10:00:00+00:00"
    assert reading.age_hours == 2.0


def test_old_reading_is_marked_stale_not_live():
    reading = parse_latest(1, 100, "Test", sensor_payload(90, "2026-11-20T12:00:00Z"), NOW)
    assert reading.status == "stale"
    assert reading.pm25 == 90  # the value is kept, but flagged
    assert reading.age_hours == 192.0


def test_stale_boundary():
    just_inside = f"2026-11-26T{12:02d}:00:00Z"  # exactly 48 hours old
    assert parse_latest(1, 1, "T", sensor_payload(1, just_inside), NOW).status == "live"
    assert STALE_AFTER_HOURS == 48
    just_outside = "2026-11-26T11:00:00Z"  # 49 hours old
    assert parse_latest(1, 1, "T", sensor_payload(1, just_outside), NOW).status == "stale"


def test_missing_or_invalid_data_is_unavailable():
    cases = [
        {"results": []},
        {"results": [{"latest": None}]},
        sensor_payload(None, "2026-11-28T10:00:00Z"),
        sensor_payload("abc", "2026-11-28T10:00:00Z"),
        sensor_payload(-5, "2026-11-28T10:00:00Z"),
    ]
    for payload in cases:
        reading = parse_latest(1, 100, "Test", payload, NOW)
        assert reading.status == "unavailable"
        assert reading.pm25 is None
        assert reading.error


def test_one_failing_sensor_does_not_break_the_others():
    client = mock_client({
        10: (200, sensor_payload(200, "2026-11-28T11:00:00Z")),
        20: (500, {"detail": "Internal Server Error"}),
        30: (200, sensor_payload(80, "2026-11-01T00:00:00Z")),
    })
    stations = {
        1: {"sensor_id": 10, "openaq_name": "A"},
        2: {"sensor_id": 20, "openaq_name": "B"},
        3: {"sensor_id": 30, "openaq_name": "C"},
    }

    readings = fetch_latest_readings(stations, client=client, now=NOW)

    assert [r.status for r in readings] == ["live", "unavailable", "stale"]
    assert [r.station_id for r in readings] == [1, 2, 3]
    assert "500" in readings[1].error
