"""Data freshness and collection status, read from pm25_readings.

Answers "is the data current, and is the hourly collector working?" without
touching the collectors: every stored reading records when it was measured
(measured_at, the start of the hour) and when it was stored (fetched_at).

Per sensor:
  - fresh    newest reading at most FRESH_HOURS old (the forecast also uses
             this limit: it is withheld when its sensor's data is older)
  - delayed  at most STALE_AFTER_HOURS old
  - stale    older than that
  - no_data  nothing stored for this sensor

Missing hours are counted between the start of each window (last 24 hours,
last 7 days) and the sensor's newest reading, so hours OpenAQ has simply not
published yet are not counted as missing; a sensor that has stopped shows up
as delayed or stale instead.
"""

from datetime import datetime, timedelta, timezone

from services.la_forecast_service import METADATA
from services.openaq import STATION_SENSORS
from services.prediction_service import MAX_DATA_AGE_HOURS

FRESH_HOURS = MAX_DATA_AGE_HOURS  # 6, same limit as the forecast
STALE_AFTER_HOURS = 12            # same thresholds as the dashboard badge
FORECAST_SENSOR_ID = METADATA["sensor"]["sensor_id"]
WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7)}


def freshness(age_hours: float | None) -> str:
    if age_hours is None:
        return "no_data"
    if age_hours <= FRESH_HOURS:
        return "fresh"
    if age_hours <= STALE_AFTER_HOURS:
        return "delayed"
    return "stale"


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(timezone.utc).isoformat() if moment else None


def _hours(delta: timedelta) -> float:
    return round(delta.total_seconds() / 3600, 1)


def missing_hours(stored_hours: set[datetime], latest: datetime | None,
                  window: timedelta, now: datetime) -> int:
    """Hours with no reading between the window start and the newest reading."""
    if latest is None:
        return int(window.total_seconds() // 3600)
    start = (now - window).replace(minute=0, second=0, microsecond=0)
    if latest < start:
        return 0  # nothing in this window at all; the sensor is reported stale
    expected = int((latest - start).total_seconds() // 3600) + 1
    present = sum(1 for hour in stored_hours if start <= hour <= latest)
    return max(expected - present, 0)


def build_status(sensors: list[dict], latest: dict, recent: dict,
                 last_stored_at: datetime | None, now: datetime) -> dict:
    """Assemble the status response from already-loaded readings.

    sensors: [{"station_id", "sensor_id", "name"}]
    latest:  {sensor_id: newest measured_at}
    recent:  {sensor_id: set of measured_at hours in the last 7 days}
    """
    rows = []
    for sensor in sensors:
        newest = latest.get(sensor["sensor_id"])
        age = _hours(now - newest) if newest else None
        hours = recent.get(sensor["sensor_id"], set())
        rows.append({
            **sensor,
            "used_by_forecast": sensor["sensor_id"] == FORECAST_SENSOR_ID,
            "latest_reading": _iso(newest),
            "age_hours": age,
            "status": freshness(age),
            "missing_hours": {name: missing_hours(hours, newest, window, now)
                              for name, window in WINDOWS.items()},
        })

    statuses = [row["status"] for row in rows]
    if statuses and all(s == "fresh" for s in statuses):
        overall = "ok"
    elif any(s == "fresh" for s in statuses):
        overall = "degraded"   # some sensors current, some not
    else:
        overall = "stale"      # nothing current: the collector may not be running

    return {
        "checked_at": _iso(now),
        "overall": overall,
        "thresholds_hours": {"fresh": FRESH_HOURS, "stale_after": STALE_AFTER_HOURS},
        "collector": {
            "last_new_reading_stored_at": _iso(last_stored_at),
            "hours_since_last_new_reading": _hours(now - last_stored_at) if last_stored_at else None,
        },
        "sensors": rows,
    }


def active_sensors() -> list[dict]:
    return [{"station_id": station_id, "sensor_id": info["sensor_id"], "name": info["openaq_name"]}
            for station_id, info in STATION_SENSORS.items()]


def load_status(connection, sensors: list[dict] | None = None,
                now: datetime | None = None) -> dict:
    """Read the newest readings for each sensor and build the status."""
    sensors = sensors if sensors is not None else active_sensors()
    now = now or datetime.now(timezone.utc)
    ids = [s["sensor_id"] for s in sensors]

    latest = dict(connection.execute(
        """SELECT sensor_id, max(measured_at) FROM pm25_readings
           WHERE sensor_id = ANY(%(ids)s) GROUP BY sensor_id""",
        {"ids": ids},
    ).fetchall())

    recent: dict[int, set] = {}
    for sensor_id, hour in connection.execute(
        """SELECT sensor_id, measured_at FROM pm25_readings
           WHERE sensor_id = ANY(%(ids)s) AND measured_at >= %(since)s""",
        {"ids": ids, "since": now - WINDOWS["7d"] - timedelta(hours=1)},
    ).fetchall():
        recent.setdefault(sensor_id, set()).add(hour)

    last_stored_at = connection.execute(
        "SELECT max(fetched_at) FROM pm25_readings WHERE sensor_id = ANY(%(ids)s)",
        {"ids": ids},
    ).fetchone()[0]

    return build_status(sensors, latest, recent, last_stored_at, now)
