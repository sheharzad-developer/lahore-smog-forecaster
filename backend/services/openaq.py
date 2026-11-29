"""Latest PM2.5 readings from OpenAQ for the dashboard's stations.

Each station is mapped to one real OpenAQ PM2.5 sensor. Every reading
keeps its actual measurement time, and readings older than
STALE_AFTER_HOURS are marked "stale" so an old value is never presented
as a live one. A failed request gives status "unavailable" for that
station instead of breaking the others.

This module only talks to OpenAQ; it does not touch the database or the
API routes.
"""

import logging
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

try:
    from services.openaq_records import check_value_and_unit
except ImportError:  # run directly: python backend/services/openaq.py
    from openaq_records import check_value_and_unit

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

BASE_URL = "https://api.openaq.org/v3"
STALE_AFTER_HOURS = 48
REQUEST_TIMEOUT_SECONDS = 30.0

logger = logging.getLogger("lahore_api")

# Dashboard station id (stations table) -> OpenAQ PM2.5 sensor.
# These are the closest active OpenAQ sensors to each sample station;
# change them here if better matches are found.
# Network details, from OpenAQ /locations (verified 2026-11-29).
# None of these sensors is a reference-grade monitor (isMonitor = false).
_AIRGRADIENT = {
    "provider": "AirGradient",
    "owner": "The Urban Unit",
    "instrument": "AirGradient Open Air Generation 1 (O-1PST)",
    "is_monitor": False,
}
_HAWANAMA = {
    "provider": "Hawanama",
    "owner": "Pakistan Air Quality Initiative (PAQI)",
    "instrument": "AirVisual",
    "is_monitor": False,
}

STATION_SENSORS = {
    1: {
        "sensor_id": 14671539,
        "openaq_name": "CERP Office",
        "proxy_for": "Gulberg III",
        **_HAWANAMA,
    },
    2: {"sensor_id": 13154528, "openaq_name": "Learning Alliance Intl. DHA", **_AIRGRADIENT},
    3: {"sensor_id": 14671552, "openaq_name": "Johar Town B LHE", **_HAWANAMA},
    4: {"sensor_id": 13192746, "openaq_name": "Model Town", **_AIRGRADIENT},
    # No OpenAQ sensor inside the Walled City; the nearest active one is
    # about 2 km away, so it is labelled as a proxy.
    5: {
        "sensor_id": 13153587,
        "openaq_name": "Civil Secretariat",
        "proxy_for": "Walled City",
        **_AIRGRADIENT,
    },
}

# OpenAQ publishes hourly data, so re-asking more often than this only
# spends API quota. The dashboard can refresh every minute safely.
CACHE_TTL_SECONDS = 600


@dataclass
class SensorReading:
    station_id: int
    sensor_id: int
    openaq_name: str
    pm25: float | None
    measured_at: str | None  # ISO 8601, UTC; when the sensor measured it
    age_hours: float | None
    status: str  # "live", "stale" or "unavailable"
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _api_key() -> str:
    key = os.getenv("OPENAQ_API_KEY")
    if not key:
        raise RuntimeError("OPENAQ_API_KEY is missing from backend/.env")
    return key


def parse_latest(
    station_id: int,
    sensor_id: int,
    openaq_name: str,
    payload: dict,
    now: datetime,
) -> SensorReading:
    """Turn an OpenAQ /sensors/{id} response into a SensorReading."""

    def unavailable(reason: str) -> SensorReading:
        return SensorReading(
            station_id, sensor_id, openaq_name, None, None, None, "unavailable", reason
        )

    results = payload.get("results") or []
    if not results:
        return unavailable("OpenAQ returned no data for this sensor.")

    latest = results[0].get("latest") or {}
    value = latest.get("value")
    measured = (latest.get("datetime") or {}).get("utc")
    unit = (results[0].get("parameter") or {}).get("units")

    if value is None or measured is None:
        logger.warning("Rejected latest reading for sensor %s: missing_value", sensor_id)
        return unavailable("Sensor has no latest measurement.")

    pm25, reason = check_value_and_unit(value, unit)
    if reason:
        logger.warning("Rejected latest reading for sensor %s: %s", sensor_id, reason)
        messages = {
            "unexpected_unit": f"Unexpected unit {unit!r}; only µg/m³ is accepted.",
            "negative_value": "Latest PM2.5 value is negative.",
        }
        return unavailable(messages.get(reason, "Latest measurement is not valid."))

    try:
        measured_at = datetime.fromisoformat(measured.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        logger.warning("Rejected latest reading for sensor %s: invalid timestamp", sensor_id)
        return unavailable("Latest measurement is not valid.")

    age = now - measured_at
    status = "stale" if age > timedelta(hours=STALE_AFTER_HOURS) else "live"

    return SensorReading(
        station_id=station_id,
        sensor_id=sensor_id,
        openaq_name=openaq_name,
        pm25=round(pm25, 1),
        measured_at=measured_at.astimezone(timezone.utc).isoformat(),
        age_hours=round(age.total_seconds() / 3600, 1),
        status=status,
    )


def fetch_latest_readings(
    station_sensors: dict = STATION_SENSORS,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> list[SensorReading]:
    """Latest PM2.5 reading for each mapped station.

    `client` and `now` can be passed in for testing.
    """
    now = now or datetime.now(timezone.utc)
    owns_client = client is None
    client = client or httpx.Client(
        base_url=BASE_URL,
        headers={"X-API-Key": _api_key()},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )

    readings = []
    try:
        for station_id, info in station_sensors.items():
            sensor_id, name = info["sensor_id"], info["openaq_name"]
            try:
                response = client.get(f"/sensors/{sensor_id}")
                response.raise_for_status()
                readings.append(
                    parse_latest(station_id, sensor_id, name, response.json(), now)
                )
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("OpenAQ sensor %s failed: %s", sensor_id, exc)
                readings.append(
                    SensorReading(
                        station_id,
                        sensor_id,
                        name,
                        None,
                        None,
                        None,
                        "unavailable",
                        f"OpenAQ request failed: {exc}",
                    )
                )
    finally:
        if owns_client:
            client.close()

    return readings


def sensor_details(info: dict | None) -> dict:
    """Provider and instrument fields for API responses (None if unmapped)."""
    info = info or {}
    return {
        "provider": info.get("provider"),
        "owner": info.get("owner"),
        "instrument": info.get("instrument"),
        "is_reference_monitor": info.get("is_monitor"),
    }


def details_for_sensor(sensor_id: int) -> dict:
    """sensor_details() looked up by OpenAQ sensor id."""
    match = next((i for i in STATION_SENSORS.values() if i["sensor_id"] == sensor_id), None)
    return sensor_details(match)


def source_label(info: dict) -> str:
    """Human-readable sensor name, marking proxies honestly."""
    if info.get("proxy_for"):
        return f"{info['openaq_name']} ({info['proxy_for']} proxy)"
    return info["openaq_name"]


_cache_lock = threading.Lock()
_cache: dict = {"readings": None, "fetched_at": None}


def get_cached_readings(
    now: datetime | None = None,
) -> tuple[list[SensorReading], datetime]:
    """Latest readings, fetched from OpenAQ at most once per CACHE_TTL_SECONDS.

    Returns the readings and when they were fetched from OpenAQ.
    Ages are recalculated on every call so they stay accurate while cached.
    """
    now = now or datetime.now(timezone.utc)

    with _cache_lock:
        fetched_at = _cache["fetched_at"]
        expired = (
            fetched_at is None
            or (now - fetched_at).total_seconds() >= CACHE_TTL_SECONDS
        )
        if expired:
            _cache["readings"] = fetch_latest_readings(now=now)
            _cache["fetched_at"] = fetched_at = now
        readings = _cache["readings"]

    return [_with_current_age(reading, now) for reading in readings], fetched_at


def _with_current_age(reading: SensorReading, now: datetime) -> SensorReading:
    if reading.measured_at is None:
        return reading

    age = now - datetime.fromisoformat(reading.measured_at)
    status = "stale" if age > timedelta(hours=STALE_AFTER_HOURS) else "live"
    return SensorReading(
        **{
            **reading.to_dict(),
            "age_hours": round(age.total_seconds() / 3600, 1),
            "status": status,
        }
    )


def clear_cache() -> None:
    with _cache_lock:
        _cache["readings"] = None
        _cache["fetched_at"] = None


if __name__ == "__main__":
    # Manual check from the project root: python backend/services/openaq.py
    for reading in fetch_latest_readings():
        print(reading.to_dict())
