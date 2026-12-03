"""Fetch hourly PM2.5 history from OpenAQ and store it in pm25_readings.

Used by the one-off backfill (backend/backfill_readings.py) and the
hourly collector (backend/collect_readings.py). Storing is idempotent:
an hour that is already stored is skipped, so re-running is always safe.
"""

import logging
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx

from services.openaq import BASE_URL, REQUEST_TIMEOUT_SECONDS, STATION_SENSORS, _api_key
from services.openaq_records import log_rejections, validate_hourly_record

PAGE_LIMIT = 1000
REQUEST_DELAY_SECONDS = 1.1  # OpenAQ allows about 60 requests per minute

# Temporary failures (network down, timeouts, rate limits, OpenAQ server
# errors) are retried after these waits; anything else fails immediately.
RETRY_DELAYS_SECONDS = (5, 20)
MAX_RETRY_AFTER_SECONDS = 60
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}

logger = logging.getLogger("lahore_api")


def make_client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"X-API-Key": _api_key()},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )


def get_with_retry(client: httpx.Client, url: str, params: dict) -> httpx.Response:
    """GET with retries for temporary failures. Raises the last error."""
    for attempt, wait in enumerate((*RETRY_DELAYS_SECONDS, None), start=1):
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in RETRY_STATUS_CODES or wait is None:
                raise
            retry_after = exc.response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                wait = min(int(retry_after), MAX_RETRY_AFTER_SECONDS)
            reason = f"HTTP {exc.response.status_code}"
        except httpx.TransportError as exc:
            if wait is None:
                raise
            reason = f"{type(exc).__name__}: {exc}"
        logger.warning("OpenAQ request failed (attempt %s, %s); retrying in %ss",
                       attempt, reason, wait)
        time.sleep(wait)
    raise AssertionError("unreachable")


def describe_error(exc: Exception) -> tuple[str, str]:
    """(kind, what to do) for a failed collection, for logs and summaries."""
    if isinstance(exc, httpx.TransportError):
        return ("network", "OpenAQ unreachable (Mac asleep or offline?). Each run re-fetches "
                "the last 48 hours, so nothing is lost if it recovers within 48 hours; "
                "after a longer outage run backend/backfill_readings.py.")
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return ("auth", "OpenAQ refused the API key: check OPENAQ_API_KEY in backend/.env.")
        if code == 429:
            return ("rate_limited", "OpenAQ rate limit reached; the next hourly run will retry.")
        if code >= 500:
            return ("openaq_server", "OpenAQ server error; the next hourly run will retry.")
        return ("http", f"OpenAQ answered HTTP {code}.")
    if isinstance(exc, ValueError):
        return ("bad_response", "OpenAQ sent a response that could not be read.")
    return ("unexpected", "Unexpected error; see the traceback above.")


def fetch_hours(client: httpx.Client, sensor_id: int, start: datetime, end: datetime,
                delay: float = REQUEST_DELAY_SECONDS,
                rejected: Counter | None = None) -> list[tuple[datetime, float]]:
    """All valid hourly readings for one sensor between start and end (UTC).

    Returns (hour start, pm25) pairs. Invalid records (missing, non-numeric
    or negative value, missing timestamp, unit other than µg/m³) are not
    stored; if `rejected` is given, each one is counted there by reason.
    """
    rows = []
    page = 1

    while True:
        response = get_with_retry(
            client,
            f"/sensors/{sensor_id}/hours",
            params={
                "datetime_from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "datetime_to": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "limit": PAGE_LIMIT,
                "page": page,
            },
        )
        batch = response.json().get("results", [])

        for item in batch:
            row, reason = validate_hourly_record(item)
            if reason:
                if rejected is not None:
                    rejected[reason] += 1
                continue
            rows.append(row)

        if len(batch) < PAGE_LIMIT:
            return rows

        page += 1
        time.sleep(delay)


def store_readings(conn, station_id: int, sensor_id: int,
                   rows: list[tuple[datetime, float]]) -> int:
    """Insert readings, skipping hours already stored. Returns rows added."""
    if not rows:
        return 0

    inserted = conn.execute(
        """
        INSERT INTO pm25_readings (station_id, sensor_id, measured_at, pm25)
        SELECT %s, %s, measured_at, pm25
        FROM unnest(%s::timestamptz[], %s::real[]) AS t(measured_at, pm25)
        ON CONFLICT (sensor_id, measured_at) DO NOTHING
        RETURNING 1
        """,
        (station_id, sensor_id, [r[0] for r in rows], [r[1] for r in rows]),
    ).fetchall()
    conn.commit()
    return len(inserted)


def collect(conn, client: httpx.Client, start: datetime, end: datetime | None = None,
            station_sensors: dict = STATION_SENSORS, delay: float = REQUEST_DELAY_SECONDS) -> list[dict]:
    """Fetch and store every mapped station's readings between start and end.

    One station failing is logged and reported; the others still run. If
    OpenAQ cannot be reached at all (after retries), the remaining sensors
    are reported as skipped instead of each waiting through its own retries.
    """
    end = end or datetime.now(timezone.utc)
    summary = []
    network_down = None

    for station_id, info in station_sensors.items():
        sensor_id = info["sensor_id"]
        row = {"station_id": station_id, "sensor_id": sensor_id, "fetched": 0,
               "added": 0, "rejected": {}, "error": None, "error_kind": None, "error_hint": None}
        if network_down:
            row.update(error=f"skipped: {network_down[0]}", error_kind="network",
                       error_hint=network_down[1])
            summary.append(row)
            continue

        rejected = Counter()
        try:
            rows = fetch_hours(client, sensor_id, start, end, delay, rejected=rejected)
            row.update(fetched=len(rows), added=store_readings(conn, station_id, sensor_id, rows))
        except (httpx.HTTPError, ValueError) as exc:
            conn.rollback()
            kind, hint = describe_error(exc)
            logger.warning("Collecting sensor %s failed (%s): %s", sensor_id, kind, exc)
            row.update(error=str(exc), error_kind=kind, error_hint=hint)
            if kind == "network":
                network_down = (str(exc), hint)
        row["rejected"] = dict(rejected)
        log_rejections(rejected, f"sensor {sensor_id}")
        summary.append(row)
        time.sleep(delay)

    return summary


def recent_window(hours: int = 48) -> datetime:
    """Start time for the hourly collector: re-fetch the last `hours`
    so readings OpenAQ publishes late still get stored."""
    return datetime.now(timezone.utc) - timedelta(hours=hours)


# ---------- history aggregation for the History page ----------

LOCAL_TZ = "Asia/Karachi"

# range -> (bucket size, number of buckets)
HISTORY_RANGES = {
    "weekly": ("day", 7),
    "monthly": ("day", 30),
    "yearly": ("month", 12),
}


def _bucket_starts(bucket: str, count: int, today) -> list:
    """The last `count` day or month start dates, oldest first (local time)."""
    if bucket == "day":
        return [today - timedelta(days=i) for i in range(count - 1, -1, -1)]

    starts, year, month = [], today.year, today.month
    for _ in range(count):
        starts.append(today.replace(year=year, month=month, day=1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return starts[::-1]


def history(
    conn,
    station_id: int,
    range_name: str,
    sensor_id: int,
    now: datetime | None = None,
) -> dict:
    """Average PM2.5 per local day (weekly, monthly) or month (yearly).

    Every point reports how many hourly readings it is based on, so gaps
    are visible. A bucket with no readings has pm25 = None, never 0.
    """
    from zoneinfo import ZoneInfo

    bucket, count = HISTORY_RANGES[range_name]
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(LOCAL_TZ)).date()
    starts = _bucket_starts(bucket, count, today)

    rows = conn.execute(
        """
        SELECT date_trunc(%(bucket)s, measured_at AT TIME ZONE %(tz)s)::date AS bucket_start,
               AVG(pm25), MAX(pm25), MIN(pm25), COUNT(*)
        FROM pm25_readings
        WHERE station_id = %(station)s
          AND sensor_id = %(sensor)s
          AND measured_at >= (%(first)s::date)::timestamp AT TIME ZONE %(tz)s
          AND measured_at <= %(now)s
        GROUP BY 1
        """,
        {"bucket": bucket, "tz": LOCAL_TZ, "station": station_id,
         "sensor": sensor_id, "first": starts[0], "now": now},
    ).fetchall()
    by_start = {row[0]: row[1:] for row in rows}

    points = []
    for start in starts:
        if bucket == "day":
            label, expected = start.strftime("%a %d %b"), 24
        else:
            next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            label, expected = start.strftime("%b %Y"), (next_month - start).days * 24

        avg, peak, low, hours = by_start.get(start, (None, None, None, 0))
        points.append({
            "label": label,
            "start": start.isoformat(),
            "pm25": round(float(avg), 1) if avg is not None else None,
            "max": round(float(peak), 1) if peak is not None else None,
            "min": round(float(low), 1) if low is not None else None,
            "hours": int(hours),
            "expected_hours": expected,
        })

    stats = conn.execute(
        """
        SELECT AVG(pm25), MAX(pm25), MIN(pm25), COUNT(*)
        FROM pm25_readings
        WHERE station_id = %(station)s
          AND sensor_id = %(sensor)s
          AND measured_at >= (%(first)s::date)::timestamp AT TIME ZONE %(tz)s
          AND measured_at <= %(now)s
        """,
        {"station": station_id, "sensor": sensor_id, "first": starts[0],
         "tz": LOCAL_TZ, "now": now},
    ).fetchone()

    span = conn.execute(
        """
        SELECT MIN(measured_at), MAX(measured_at)
        FROM pm25_readings
        WHERE station_id = %s AND sensor_id = %s
        """,
        (station_id, sensor_id),
    ).fetchone()

    return {
        "range": range_name,
        "bucket": bucket,
        "timezone": LOCAL_TZ,
        "points": points,
        "stats": {
            "average": round(float(stats[0]), 1) if stats[0] is not None else None,
            "max": round(float(stats[1]), 1) if stats[1] is not None else None,
            "min": round(float(stats[2]), 1) if stats[2] is not None else None,
            "hours": int(stats[3]),
        },
        "first_reading": span[0].isoformat() if span[0] else None,
        "last_reading": span[1].isoformat() if span[1] else None,
    }
