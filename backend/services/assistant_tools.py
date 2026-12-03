"""Facts the smog assistant may use, gathered from the project's own data.

Everything here is computed by code from PostgreSQL, the forecast model and
its metadata; the language model only words an answer from these facts.
Missing data is reported as missing (None plus a reason), never estimated.

Measurements and predictions are kept in separate sections, and every
measurement carries the time it was measured.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from services import data_status, la_forecast_service, readings_history
from services.openaq import STATION_SENSORS

LOCAL_TZ = ZoneInfo("Asia/Karachi")

# US EPA PM2.5 categories (2024 revision), defined for 24-hour average
# concentrations. Used only to explain what a number means; the dashboard
# shows raw PM2.5, not an AQI.
PM25_CATEGORIES = [
    {"category": "Good", "from": 0.0, "to": 9.0},
    {"category": "Moderate", "from": 9.1, "to": 35.4},
    {"category": "Unhealthy for sensitive groups", "from": 35.5, "to": 55.4},
    {"category": "Unhealthy", "from": 55.5, "to": 125.4},
    {"category": "Very unhealthy", "from": 125.5, "to": 225.4},
    {"category": "Hazardous", "from": 225.5, "to": None},
]

BACKGROUND = {
    "pm25": ("PM2.5 is particulate matter 2.5 micrometres across or smaller, measured in "
             "micrograms per cubic metre (µg/m³). It is small enough to reach deep into the "
             "lungs. The WHO 2021 guideline for a 24-hour average is 15 µg/m³."),
    "smog_factors": ("General background, not computed from this project's data: Lahore's "
                     "winter smog comes from vehicle exhaust, industry and brick kilns, crop "
                     "residue burning in the region, and dust, trapped near the ground by "
                     "cold, still air (temperature inversions) and low wind."),
    "pm25_categories_note": ("Categories are the US EPA's for 24-hour averages; applying them to "
                             "a single hourly reading is only a rough guide."),
}


def local_time(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M") + " Lahore time"


def category(pm25: float | None) -> str | None:
    if pm25 is None:
        return None
    for band in PM25_CATEGORIES:
        if band["to"] is None or pm25 <= band["to"] + 0.05:
            return band["category"]
    return None


def _round(value) -> float | None:
    return None if value is None else round(float(value), 1)


def area_names(conn) -> dict[int, str]:
    """Area each station's sensor represents (the proxied area for proxies)."""
    neighbourhoods = dict(conn.execute("SELECT id, neighbourhood FROM stations").fetchall())
    return {station_id: info.get("proxy_for") or neighbourhoods.get(station_id) or info["openaq_name"]
            for station_id, info in STATION_SENSORS.items()}


def current_readings(conn, now: datetime) -> list[dict]:
    """Newest stored reading per monitored sensor, with freshness."""
    status = {s["sensor_id"]: s for s in data_status.load_status(conn, now=now)["sensors"]}
    areas = area_names(conn)
    latest = {
        sensor_id: (measured_at, pm25)
        for sensor_id, measured_at, pm25 in conn.execute(
            """SELECT DISTINCT ON (sensor_id) sensor_id, measured_at, pm25
               FROM pm25_readings WHERE sensor_id = ANY(%(ids)s)
               ORDER BY sensor_id, measured_at DESC""",
            {"ids": [info["sensor_id"] for info in STATION_SENSORS.values()]},
        ).fetchall()
    }

    rows = []
    for station_id, info in STATION_SENSORS.items():
        measured_at, pm25 = latest.get(info["sensor_id"], (None, None))
        sensor_status = status.get(info["sensor_id"], {})
        rows.append({
            "area": areas[station_id],
            "sensor": info["openaq_name"],
            "sensor_id": info["sensor_id"],
            "proxy": (f"no sensor inside {info['proxy_for']}; nearest sensor used"
                      if info.get("proxy_for") else None),
            "pm25": _round(pm25),
            "category": category(_round(pm25)),
            "measured_at": local_time(measured_at),
            "age_hours": sensor_status.get("age_hours"),
            "freshness": sensor_status.get("status", "no_data"),
        })
    return rows


def highest_current(readings: list[dict]) -> dict:
    """Highest reading among sensors whose data is fresh."""
    fresh = [r for r in readings if r["freshness"] == "fresh" and r["pm25"] is not None]
    if not fresh:
        return {"result": None, "reason": "No sensor has a fresh reading, so there is no current highest."}
    top = max(fresh, key=lambda r: r["pm25"])
    return {"result": {k: top[k] for k in ("area", "sensor", "pm25", "measured_at")},
            "compared": len(fresh), "of": len(readings)}


def seven_day_trend(conn, now: datetime) -> list[dict]:
    """Daily average PM2.5 for the last 7 Lahore days, per monitored sensor."""
    areas = area_names(conn)
    trends = []
    for station_id, info in STATION_SENSORS.items():
        result = readings_history.history(conn, station_id, "weekly", info["sensor_id"], now=now)
        days = [{"day": p["label"], "average_pm25": _round(p["pm25"]), "hours_reported": p["hours"]}
                for p in result["points"]]
        with_data = [d for d in days if d["average_pm25"] is not None]
        trends.append({
            "area": areas[station_id],
            "sensor": info["openaq_name"],
            "days": days,
            "first_day_average": with_data[0]["average_pm25"] if with_data else None,
            "last_day_average": with_data[-1]["average_pm25"] if with_data else None,
            # Computed here so the language model never has to do arithmetic
            "change_first_to_last_day_pct": (
                _round((with_data[-1]["average_pm25"] - with_data[0]["average_pm25"])
                       / with_data[0]["average_pm25"] * 100)
                if len(with_data) >= 2 and with_data[0]["average_pm25"] else None),
            "last_day_is_partial": bool(days and days[-1]["hours_reported"] < 24),
            "week_average": _round(result["stats"]["average"]),
            "week_max_hourly": _round(result["stats"]["max"]),
        })
    return trends


def forecast_facts(conn) -> dict:
    """The 24h forecast if it can be made now; otherwise why not."""
    sensor = la_forecast_service.METADATA["sensor"]["name"]
    readings = la_forecast_service.load_readings(conn)
    if readings.empty:
        return {"sensor": sensor, "available": False, "reason": "No stored readings for the forecast sensor."}
    try:
        result = la_forecast_service.forecast(readings)
    except la_forecast_service.ModelFilesMissing:
        return {"sensor": sensor, "available": False,
                "reason": "The trained model file is missing or failed its checksum."}
    except ValueError as exc:
        return {"sensor": sensor, "available": False, "reason": str(exc)}

    return {
        "sensor": sensor,
        "available": True,
        "based_on_reading": {"pm25": _round(result["current_pm25"]),
                             "measured_at": local_time(datetime.fromisoformat(result["latest_reading"]))},
        "horizons": [
            {
                "hours_ahead": h["horizon_hours"],
                "predicted_pm25": _round(h["pm25"]),
                "for_time": local_time(datetime.fromisoformat(h["forecast_time"])),
                "available": h["available"],
                "reason_unavailable": h["reason"],
            }
            for h in result["horizons"]
        ],
    }


def model_facts() -> dict:
    meta = la_forecast_service.METADATA
    h24 = meta["horizons"]["24"]
    return {
        "sensor": meta["sensor"]["name"],
        "model": "random forest, 24 hours ahead, from the sensor's own recent readings and time features",
        "held_out_test": {
            "period": "September to November 2026",
            "mae": h24["test"]["mae"],
            "persistence_mae": h24["test"]["persistence_mae"],
            "improvement_over_persistence_pct": h24["test"]["improvement_over_persistence_pct"],
            "months_beating_persistence": h24["test"]["months_beating_persistence"],
        },
        "walk_forward_improvement_pct": h24["walk_forward"]["pooled_improvement_pct"],
        "unavailable_horizons": {
            f"{h}h": la_forecast_service.UNAVAILABLE_REASON
            for h, info in meta["horizons"].items() if not info.get("available")
        },
        "limitations": [
            "One low-cost sensor; not a citywide forecast.",
            "No weather data is used yet.",
            "Errors of tens of µg/m³ are normal; it struggled in November's heaviest smog.",
            "After very polluted hours (150 µg/m³ or more) it tends to overestimate the next day.",
            "Low-cost sensors are less precise than reference monitors.",
        ],
        "persistence_means": "assuming the level in 24 hours equals the level now",
    }


def gather_facts(conn, now: datetime | None = None) -> dict:
    """Everything the assistant may cite, with the time it was gathered."""
    now = now or datetime.now(timezone.utc)
    readings = current_readings(conn, now)
    return {
        "gathered_at": local_time(now),
        "data_source": "OpenAQ, hourly readings stored in PostgreSQL",
        "freshness_rule": (f"fresh = newest reading at most {data_status.FRESH_HOURS} h old; "
                           f"delayed = up to {data_status.STALE_AFTER_HOURS} h; stale = older"),
        "measurements": {
            "current_by_sensor": readings,
            "highest_current": highest_current(readings),
            "last_7_days": seven_day_trend(conn, now),
        },
        "predictions": {"forecast_24h": forecast_facts(conn)},
        "model": model_facts(),
        "background": {**BACKGROUND, "pm25_categories": PM25_CATEGORIES},
    }
