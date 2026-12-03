"""Live forecasts from the Learning Alliance v2 models.

Uses the exact feature code the models were trained with
(ml/src/la_features.py), so training and inference cannot drift apart.
Only horizons that passed the held-out test gate are predicted; the
others are reported as unavailable instead of returning a number.
"""

import functools
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from services.prediction_service import MAX_DATA_AGE_HOURS, validate_data_freshness
from services.openaq import details_for_sensor
from services import model_files

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = PROJECT_ROOT / "ml" / "models"
METADATA_PATH = MODEL_DIR / "learning_alliance_v2_metadata.json"
# Readings come from PostgreSQL (pm25_readings, filled hourly by
# backend/collect_readings.py). 240 hours covers the longest feature window
# (168 h) and the longest daily view (10 days).
READINGS_WINDOW_HOURS = 240

# Shared feature code lives with the ML pipeline
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "src"))
from la_features import LOCAL_TZ, build_features, hourly_series  # noqa: E402

UNAVAILABLE_REASON = (
    "Did not beat the persistence baseline on held-out test data, "
    "so no forecast is shown for this horizon."
)


METADATA = json.loads(METADATA_PATH.read_text())
FEATURES = METADATA["features"]


class ModelFilesMissing(RuntimeError):
    """The trained model files are not on this machine (they are not in Git)."""


class ModelFileCorrupt(ModelFilesMissing):
    """A model file is present but does not match its release checksum."""


@functools.cache
def get_models() -> dict:
    """Load the horizons that passed the test gate, on first use.

    Not loaded at import time, so the API (and its tests) can start on a
    machine without the trained model files, such as CI.
    """
    models = {}
    for horizon, info in METADATA["horizons"].items():
        if not info.get("available"):
            continue

        path = MODEL_DIR / info["model_file"]
        if not path.exists():
            raise ModelFilesMissing(f"Model file not found: ml/models/{info['model_file']}")
        # Unpickling runs code: only load a file that matches its release checksum
        try:
            model_files.verify(path, model_files.load_manifest())
        except model_files.ModelFileInvalid as exc:
            raise ModelFileCorrupt(str(exc)) from exc
        model = joblib.load(path)
        if list(model.feature_names_in_) != FEATURES:
            raise ValueError(f"Feature mismatch in {horizon}-hour v2 model.")
        models[int(horizon)] = model

    return models




def load_readings(connection, sensor_id: int | None = None,
                  hours: int = READINGS_WINDOW_HOURS) -> pd.DataFrame:
    """Hourly readings of the forecast sensor from PostgreSQL.

    Returns columns timestamp (UTC) and pm25, oldest first: the same shape the
    feature code expects. The window ends at the newest stored reading, not at
    "now", so old data is still returned and the freshness check in
    latest_features() decides whether a forecast may be made from it.
    An empty frame means the sensor has no readings at all.
    """
    if sensor_id is None:
        sensor_id = METADATA["sensor"]["sensor_id"]
    rows = connection.execute(
        """
        SELECT measured_at, pm25
        FROM pm25_readings
        WHERE sensor_id = %(sensor_id)s
          AND measured_at > (
              SELECT max(measured_at) FROM pm25_readings WHERE sensor_id = %(sensor_id)s
          ) - make_interval(hours => %(hours)s)
        ORDER BY measured_at
        """,
        {"sensor_id": sensor_id, "hours": hours},
    ).fetchall()
    readings = pd.DataFrame(rows, columns=["timestamp", "pm25"])
    readings["timestamp"] = pd.to_datetime(readings["timestamp"], utc=True)
    return readings


def latest_features(readings: pd.DataFrame) -> tuple[pd.DataFrame, pd.Timestamp]:
    """Features for the newest reading. Raises ValueError if unusable."""
    features = build_features(readings)
    latest = features.iloc[[-1]]
    latest_timestamp = latest["timestamp"].iloc[0]

    validate_data_freshness(latest_timestamp, MAX_DATA_AGE_HOURS)

    missing = [name for name in FEATURES if pd.isna(latest[name].iloc[0])]
    if missing:
        raise ValueError(
            "Not enough recent history to build forecast features "
            f"(missing: {', '.join(missing)})."
        )

    return latest, latest_timestamp


def forecast(readings: pd.DataFrame) -> dict:
    latest, latest_timestamp = latest_features(readings)
    current_pm25 = float(latest["pm25"].iloc[0])

    models = get_models()
    horizons = []
    for horizon_key, info in METADATA["horizons"].items():
        horizon = int(horizon_key)
        entry = {
            "horizon_hours": horizon,
            "forecast_time": (latest_timestamp + pd.Timedelta(hours=horizon)).isoformat(),
            "available": horizon in models,
            "pm25": None,
            "reason": None,
            "model": info["model"],
            "test_mae": info.get("test", {}).get("mae"),
            "test_improvement_over_persistence_pct":
                info.get("test", {}).get("improvement_over_persistence_pct"),
        }

        if horizon in models:
            raw = float(models[horizon].predict(latest[FEATURES])[0])
            if info["target_mode"] == "change":
                raw += current_pm25
            entry["pm25"] = round(max(0.0, raw), 2)
        else:
            entry["reason"] = UNAVAILABLE_REASON

        horizons.append(entry)

    return {
        "station": METADATA["sensor"]["name"],
        "sensor_id": METADATA["sensor"]["sensor_id"],
        **details_for_sensor(METADATA["sensor"]["sensor_id"]),
        "location_id": METADATA["sensor"]["location_id"],
        "latest_reading": latest_timestamp.isoformat(),
        "current_pm25": round(current_pm25, 2),
        "unit": "µg/m³",
        # Kept for the existing dashboard: null means "unavailable"
        "forecasts": {f"{h['horizon_hours']}h": h["pm25"] for h in horizons},
        "horizons": horizons,
        "data_source": "OpenAQ",
        "model": "HistGradientBoosting / RandomForest (per horizon)",
        "model_version": METADATA["version"],
    }


def daily_averages(readings: pd.DataFrame, days: int = 7) -> dict:
    """Daily mean PM2.5 for the last `days` Lahore calendar days.

    Each day reports how many hourly readings it is based on, so partial
    days (today, or days with sensor gaps) are visible rather than hidden.
    """
    series = hourly_series(readings).dropna()
    if series.empty:
        raise ValueError("No readings available.")

    local = series.tz_convert(LOCAL_TZ)
    last_day = local.index.max().normalize()
    first_day = last_day - pd.Timedelta(days=days - 1)
    local = local[local.index >= first_day]

    grouped = local.groupby(local.index.date)
    result = []
    for day in pd.date_range(first_day, last_day, freq="D"):
        values = grouped.get_group(day.date()) if day.date() in grouped.groups else None
        result.append({
            "date": day.strftime("%Y-%m-%d"),
            "label": day.strftime("%a %d %b"),
            "pm25": round(float(values.mean()), 1) if values is not None else None,
            "hours": int(len(values)) if values is not None else 0,
        })

    return {
        "station": METADATA["sensor"]["name"],
        "sensor_id": METADATA["sensor"]["sensor_id"],
        **details_for_sensor(METADATA["sensor"]["sensor_id"]),
        "unit": "µg/m³",
        "data_source": "OpenAQ",
        "timezone": LOCAL_TZ,
        "latest_reading": series.index.max().isoformat(),
        "days": result,
    }


def sensor_summary(readings: pd.DataFrame) -> dict:
    """Headline statistics from real readings of the forecast sensor.

    Works with old data too (unlike forecasts): the age of the latest
    reading is reported so the dashboard can say how current it is.
    """
    series = hourly_series(readings).dropna()
    if series.empty:
        raise ValueError("No readings available.")

    latest_time = series.index.max()
    last_24h = series[series.index > latest_time - pd.Timedelta(hours=24)]
    last_7d = series[series.index > latest_time - pd.Timedelta(days=7)]
    age_hours = (pd.Timestamp.now(tz="UTC") - latest_time).total_seconds() / 3600

    return {
        "station": METADATA["sensor"]["name"],
        "sensor_id": METADATA["sensor"]["sensor_id"],
        **details_for_sensor(METADATA["sensor"]["sensor_id"]),
        "unit": "µg/m³",
        "data_source": "OpenAQ",
        "latest_reading": latest_time.isoformat(),
        "latest_age_hours": round(age_hours, 1),
        "current_pm25": round(float(series.iloc[-1]), 1),
        "average_24h": round(float(last_24h.mean()), 1),
        "hours_reported_24h": int(len(last_24h)),
        "peak_7d": round(float(last_7d.max()), 1),
        "peak_7d_time": last_7d.idxmax().isoformat(),
        "average_7d": round(float(last_7d.mean()), 1),
        "hours_reported_7d": int(len(last_7d)),
    }
