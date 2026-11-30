"""Tests for OpenAQ record validation and rejection counting (changes 1 and 2)."""

import importlib
import logging
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from services import readings_history as rh
from services.openaq import parse_latest
from services.openaq_records import (
    ACCEPTED_UNITS,
    check_value_and_unit,
    log_rejections,
    validate_hourly_record,
)

UG = "µg/m³"        # micro sign, as OpenAQ sends it
UG_GREEK = "μg/m³"  # Greek mu, visually identical
UTC = timezone.utc


def record(value, unit=UG, hour="2026-11-28T10:00:00Z"):
    item = {"value": value, "parameter": {"name": "pm25", "units": unit}}
    if hour is not None:
        item["period"] = {"datetimeFrom": {"utc": hour}}
    return item


# ---------- individual rules ----------

@pytest.mark.parametrize("value", [0, 0.0, 0.0251, 150.5, 999])
def test_valid_values_including_zero_are_accepted(value):
    row, reason = validate_hourly_record(record(value))
    assert reason is None
    assert row == (datetime(2026, 11, 28, 10, tzinfo=UTC), float(value))


def test_zero_is_kept_exactly():
    row, _ = validate_hourly_record(record(0.0))
    assert row[1] == 0.0


def test_both_micro_spellings_are_accepted():
    assert UG in ACCEPTED_UNITS and UG_GREEK in ACCEPTED_UNITS
    assert validate_hourly_record(record(10, unit=UG_GREEK))[1] is None


@pytest.mark.parametrize("value, unit, reason", [
    (None, UG, "missing_value"),
    ("abc", UG, "non_numeric_value"),
    (float("nan"), UG, "non_numeric_value"),
    (True, UG, "non_numeric_value"),
    (-0.5, UG, "negative_value"),
    (10, "ppm", "unexpected_unit"),
    (10, "ug/m3", "unexpected_unit"),   # ASCII spelling is not what OpenAQ sends
    (10, None, "unexpected_unit"),      # unit missing entirely
])
def test_invalid_records_are_rejected_with_a_reason(value, unit, reason):
    assert check_value_and_unit(value, unit) == (None, reason)
    assert validate_hourly_record(record(value, unit=unit)) == (None, reason)


def test_missing_timestamp_is_rejected():
    assert validate_hourly_record(record(10, hour=None)) == (None, "missing_timestamp")


def test_unit_is_checked_before_value():
    # a negative value in the wrong unit is reported as the unit problem
    assert check_value_and_unit(-5, "ppm") == (None, "unexpected_unit")


# ---------- counting in the collector ----------

def mock_client(pages):
    def handler(request):
        return httpx.Response(200, json={"results": pages[int(request.url.params["page"])]})
    return httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler))


def test_fetch_hours_counts_each_rejection_by_reason():
    page = [
        record(0.0, hour="2026-11-28T10:00:00Z"),
        record(25.0, hour="2026-11-28T11:00:00Z"),
        record(None, hour="2026-11-28T12:00:00Z"),
        record(-3, hour="2026-11-28T13:00:00Z"),
        record(40, unit="ppm", hour="2026-11-28T14:00:00Z"),
        record(41, unit="ppm", hour="2026-11-28T15:00:00Z"),
    ]
    rejected = Counter()
    rows = rh.fetch_hours(mock_client({1: page}), 1, datetime(2026, 11, 28, tzinfo=UTC),
                          datetime(2026, 11, 29, tzinfo=UTC), delay=0, rejected=rejected)

    assert [value for _, value in rows] == [0.0, 25.0]
    assert rejected == Counter(missing_value=1, negative_value=1, unexpected_unit=2)


def test_fetch_hours_still_works_without_a_counter():
    rows = rh.fetch_hours(mock_client({1: [record(5), record(-1)]}), 1,
                          datetime(2026, 11, 28, tzinfo=UTC), datetime(2026, 11, 29, tzinfo=UTC),
                          delay=0)
    assert len(rows) == 1


def test_collect_reports_and_logs_rejections(monkeypatch, caplog):
    class FakeConn:
        def rollback(self):
            pass

    def fake_fetch(client, sensor_id, start, end, delay, rejected=None):
        rejected["negative_value"] += 2
        return [(datetime(2026, 11, 28, tzinfo=UTC), 50.0)]

    monkeypatch.setattr(rh, "fetch_hours", fake_fetch)
    monkeypatch.setattr(rh, "store_readings", lambda conn, s, sensor, rows: len(rows))

    with caplog.at_level(logging.WARNING, logger="lahore_api"):
        summary = rh.collect(FakeConn(), None, datetime(2026, 11, 27, tzinfo=UTC),
                             station_sensors={1: {"sensor_id": 10}}, delay=0)

    assert summary[0]["rejected"] == {"negative_value": 2}
    assert "Rejected 2 OpenAQ record(s) for sensor 10: negative_value=2" in caplog.text


def test_no_log_when_nothing_is_rejected(caplog):
    with caplog.at_level(logging.WARNING, logger="lahore_api"):
        log_rejections(Counter(), "sensor 10")
    assert caplog.text == ""


# ---------- latest-reading path ----------

NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)


def latest_payload(value, units=UG):
    return {"results": [{"parameter": {"name": "pm25", "units": units},
                         "latest": {"value": value, "datetime": {"utc": "2026-11-28T10:00:00Z"}}}]}


def test_latest_reading_with_wrong_unit_is_unavailable(caplog):
    with caplog.at_level(logging.WARNING, logger="lahore_api"):
        reading = parse_latest(1, 99, "Test", latest_payload(30, units="ppm"), NOW)
    assert reading.status == "unavailable"
    assert reading.pm25 is None
    assert "Unexpected unit" in reading.error
    assert "unexpected_unit" in caplog.text


def test_latest_zero_reading_is_live():
    reading = parse_latest(1, 99, "Test", latest_payload(0.0), NOW)
    assert reading.status == "live" and reading.pm25 == 0.0


# ---------- live forecast collector (ml/src) ----------

@pytest.fixture
def live_collector(monkeypatch):
    # Importing the script must not reconfigure the test run's logging
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: None)
    ml_src = str(Path(__file__).resolve().parents[2] / "ml" / "src")
    monkeypatch.syspath_prepend(ml_src)
    sys.modules.pop("fetch_learning_alliance_latest", None)
    return importlib.import_module("fetch_learning_alliance_latest")


def test_live_collector_keeps_valid_rows_and_counts_rejections(live_collector):
    rows, rejected = live_collector.parse_records([
        record(0.0, hour="2026-11-28T10:00:00Z"),
        record(80, hour="2026-11-28T11:00:00Z"),
        record(None, hour="2026-11-28T12:00:00Z"),
        record(90, unit="ppm", hour="2026-11-28T13:00:00Z"),
    ])
    assert [value for _, value in rows] == [0.0, 80.0]
    assert rejected == Counter(missing_value=1, unexpected_unit=1)


# ---------- infinity (separate minimal fix) ----------

@pytest.mark.parametrize("value", [float("inf"), float("-inf"), "inf", "Infinity", "-Infinity"])
def test_positive_and_negative_infinity_are_rejected(value):
    assert check_value_and_unit(value, UG) == (None, "non_finite_value")
    assert validate_hourly_record(record(value)) == (None, "non_finite_value")


def test_negative_infinity_is_reported_as_non_finite_not_negative():
    assert check_value_and_unit(float("-inf"), UG)[1] == "non_finite_value"


def test_existing_rules_unchanged_by_infinity_fix():
    assert check_value_and_unit(0, UG) == (0.0, None)                       # zero accepted
    assert check_value_and_unit(float("nan"), UG) == (None, "non_numeric_value")
    assert check_value_and_unit(None, UG) == (None, "missing_value")
    assert check_value_and_unit(-1, UG) == (None, "negative_value")
    assert check_value_and_unit(763.0, UG) == (763.0, None)                 # no upper threshold


def test_fetch_hours_counts_infinity_rejections():
    # Standard JSON has no infinity, but Python's parser (used by httpx)
    # accepts the non-standard tokens Infinity / -Infinity, so send them raw.
    unit = '{"name": "pm25", "units": "\u00b5g/m\u00b3"}'
    body = ('{"results": ['
            f'{{"value": 50.0, "parameter": {unit}, "period": {{"datetimeFrom": {{"utc": "2026-11-28T10:00:00Z"}}}}}},'
            f'{{"value": Infinity, "parameter": {unit}, "period": {{"datetimeFrom": {{"utc": "2026-11-28T11:00:00Z"}}}}}},'
            f'{{"value": -Infinity, "parameter": {unit}, "period": {{"datetimeFrom": {{"utc": "2026-11-28T12:00:00Z"}}}}}}'
            ']}')
    raw_client = httpx.Client(base_url="https://x", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=body.encode(), headers={"content-type": "application/json"})))
    rejected = Counter()
    rows = rh.fetch_hours(raw_client, 1, datetime(2026, 11, 28, tzinfo=UTC),
                          datetime(2026, 11, 29, tzinfo=UTC), delay=0, rejected=rejected)
    assert [value for _, value in rows] == [50.0]
    assert rejected == Counter(non_finite_value=2)
