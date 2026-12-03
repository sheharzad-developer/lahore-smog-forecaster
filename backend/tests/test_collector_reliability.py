"""Collector reliability: retries, error descriptions, run records.

No network or real data: OpenAQ is a mock transport and the database is
replaced where a run is simulated.
"""

import json
from datetime import datetime, timezone

import httpx
import pytest

import collect_readings
from services import readings_history as rh

UTC = timezone.utc


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """Record retry waits instead of sleeping."""
    waits = []
    monkeypatch.setattr(rh.time, "sleep", waits.append)
    return waits


def client_answering(*answers):
    """A client whose successive requests get these answers (Response or exception)."""
    calls = []

    def handler(request):
        answer = answers[min(len(calls), len(answers) - 1)]
        calls.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler)), calls


OK = httpx.Response(200, json={"results": []})


# ---------- get_with_retry ----------

def test_a_network_error_is_retried_then_succeeds(no_waiting):
    client, calls = client_answering(httpx.ConnectError("[Errno 12] Cannot allocate memory"), OK)
    assert rh.get_with_retry(client, "/s", {}).status_code == 200
    assert len(calls) == 2
    assert no_waiting == [rh.RETRY_DELAYS_SECONDS[0]]


@pytest.mark.parametrize("code", [500, 502, 503, 504])
def test_openaq_server_errors_are_retried(code):
    client, calls = client_answering(httpx.Response(code), OK)
    assert rh.get_with_retry(client, "/s", {}).status_code == 200
    assert len(calls) == 2


def test_rate_limit_waits_for_retry_after_capped(no_waiting):
    client, _ = client_answering(httpx.Response(429, headers={"Retry-After": "7"}),
                                 httpx.Response(429, headers={"Retry-After": "999"}), OK)
    rh.get_with_retry(client, "/s", {})
    assert no_waiting == [7, rh.MAX_RETRY_AFTER_SECONDS]


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_client_errors_are_not_retried(code):
    client, calls = client_answering(httpx.Response(code))
    with pytest.raises(httpx.HTTPStatusError):
        rh.get_with_retry(client, "/s", {})
    assert len(calls) == 1


def test_gives_up_after_the_last_retry():
    client, calls = client_answering(httpx.ConnectError("down"))
    with pytest.raises(httpx.ConnectError):
        rh.get_with_retry(client, "/s", {})
    assert len(calls) == len(rh.RETRY_DELAYS_SECONDS) + 1


# ---------- describe_error ----------

def status_error(code):
    request = httpx.Request("GET", "https://x")
    return httpx.HTTPStatusError("x", request=request, response=httpx.Response(code, request=request))


@pytest.mark.parametrize("exc, kind", [
    (httpx.ConnectError("x"), "network"),
    (httpx.ReadTimeout("x"), "network"),
    (status_error(401), "auth"),
    (status_error(429), "rate_limited"),
    (status_error(503), "openaq_server"),
    (status_error(404), "http"),
    (ValueError("x"), "bad_response"),
])
def test_errors_are_described_by_kind(exc, kind):
    described_kind, hint = rh.describe_error(exc)
    assert described_kind == kind
    assert hint


def test_auth_hint_names_the_setting_but_not_its_value():
    _, hint = rh.describe_error(status_error(401))
    assert "OPENAQ_API_KEY" in hint


# ---------- collect ----------

class FakeConn:
    def rollback(self):
        pass


SENSORS = {1: {"sensor_id": 10}, 2: {"sensor_id": 20}, 3: {"sensor_id": 30}}


def test_network_down_skips_the_remaining_sensors(monkeypatch):
    attempts = []

    def unreachable(client, sensor_id, start, end, delay, rejected=None):
        attempts.append(sensor_id)
        raise httpx.ConnectError("[Errno 12] Cannot allocate memory")

    monkeypatch.setattr(rh, "fetch_hours", unreachable)
    summary = rh.collect(FakeConn(), None, datetime(2026, 12, 1, tzinfo=UTC),
                         station_sensors=SENSORS, delay=0)

    assert attempts == [10]  # only the first sensor waited through retries
    assert [row["error_kind"] for row in summary] == ["network"] * 3
    assert summary[1]["error"].startswith("skipped:")
    assert all(row["added"] == 0 for row in summary)


def test_a_non_network_failure_does_not_skip_the_others(monkeypatch):
    def fetch(client, sensor_id, start, end, delay, rejected=None):
        if sensor_id == 10:
            raise status_error(404)
        return [(datetime(2026, 12, 1, tzinfo=UTC), 50.0)]

    monkeypatch.setattr(rh, "fetch_hours", fetch)
    monkeypatch.setattr(rh, "store_readings", lambda conn, s, sensor, rows: len(rows))
    summary = rh.collect(FakeConn(), None, datetime(2026, 12, 1, tzinfo=UTC),
                         station_sensors=SENSORS, delay=0)

    assert [row["added"] for row in summary] == [0, 1, 1]
    assert summary[0]["error_kind"] == "http"


# ---------- run records and log lines ----------

STARTED = datetime(2026, 12, 3, 9, 20, tzinfo=UTC)


def row(sensor_id, added=0, error=None, kind=None, hint=None, rejected=None):
    return {"station_id": 1, "sensor_id": sensor_id, "fetched": added, "added": added,
            "rejected": rejected or {}, "error": error, "error_kind": kind, "error_hint": hint}


def test_successful_run_record_and_summary_line():
    record = collect_readings.run_record(STARTED, 4.04, [row(10, 2), row(20, 1)], 57719)

    assert record["ok"] is True and record["added"] == 3 and record["failed_sensors"] == []
    assert collect_readings.summary_line(record) == (
        "[2026-12-03 09:20 UTC] Added 3 new readings (57719 total) in 4.0s. "
        "Rejected records: none. Failed sensors: none")


def test_failures_are_grouped_by_kind_with_advice():
    summary = [row(10, error="[Errno 12] Cannot allocate memory", kind="network", hint="Check the network."),
               row(20, error="skipped: [Errno 12] Cannot allocate memory", kind="network", hint="Check the network."),
               row(30, 1)]
    record = collect_readings.run_record(STARTED, 25.0, summary, 57719)

    assert record["ok"] is False and record["failed_sensors"] == [10, 20]
    assert collect_readings.failure_lines(summary) == [
        "FAILED (network) sensors 10, 20: [Errno 12] Cannot allocate memory. Check the network."]


def test_each_run_appends_one_json_line(tmp_path):
    path = tmp_path / "logs" / "collector-runs.jsonl"
    for added in (0, 2):
        collect_readings.append_run(collect_readings.run_record(STARTED, 1.0, [row(10, added)], 5), path)

    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["added"] for line in lines] == [0, 2]  # a run that adds nothing is still recorded


def test_a_run_that_cannot_reach_the_database_is_recorded_and_fails(tmp_path, monkeypatch, capsys):
    def unreachable():
        raise RuntimeError("DATABASE_URL is not set.")

    path = tmp_path / "runs.jsonl"
    monkeypatch.setattr(collect_readings, "get_db_connection", unreachable)
    monkeypatch.setattr(collect_readings, "RUNS_LOG", path)

    assert collect_readings.main() == 1

    record = json.loads(path.read_text())
    assert record["ok"] is False and record["error"] == "RuntimeError: DATABASE_URL is not set."
    assert "FAILED (run): RuntimeError" in capsys.readouterr().err
