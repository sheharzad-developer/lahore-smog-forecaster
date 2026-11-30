"""Fetch recent Learning Alliance PM2.5 readings for live forecasting.

Run hourly by the macOS LaunchAgent (from the project root):

    python ml/src/fetch_learning_alliance_latest.py

Safety rules:
- Writes atomically (temp file, then swap), so the API never reads a
  half-written CSV and a failed run keeps the previous file.
- Refuses data older than MAX_DATA_AGE_HOURS.
- Never replaces stored data with data that ends earlier.
The historical training dataset is never touched.
"""

import logging
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import requests

from collect_data import BASE_URL, OPENAQ_API_KEY

# Shared OpenAQ validation rules (same as the database collector)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from services.openaq_records import validate_hourly_record  # noqa: E402

SENSOR_ID = 13154528  # Learning Alliance Intl. DHA (location 4527173)
OUTPUT_PATH = Path("ml/data/raw/learning_alliance_pm25_latest.csv")

# v2 features use up to the previous 168 hours (with 75% coverage), so
# fetch 10 days to leave room for gaps.
HOURS_TO_FETCH = 240

# Matches MAX_DATA_AGE_HOURS in backend/services/prediction_service.py
MAX_DATA_AGE_HOURS = 6

Path("logs").mkdir(exist_ok=True)
logging.basicConfig(
    filename="logs/collector-error.log",
    level=logging.ERROR,
    format="%(asctime)s %(levelname)s %(message)s",
)


def parse_records(results: list[dict]) -> tuple[list, Counter]:
    """Valid (timestamp, pm25) rows, plus rejected records counted by reason."""
    rows, rejected = [], Counter()
    for item in results:
        row, reason = validate_hourly_record(item)
        if reason:
            rejected[reason] += 1
        else:
            rows.append(row)
    return rows, rejected


def fetch_latest():
    if not OPENAQ_API_KEY:
        raise ValueError("OPENAQ_API_KEY is missing from ml/.env")

    now = pd.Timestamp.now(tz="UTC")
    request_end = now.floor("h")
    start = request_end - pd.Timedelta(hours=HOURS_TO_FETCH)

    response = requests.get(
        f"{BASE_URL}/sensors/{SENSOR_ID}/hours",
        headers={"X-API-Key": OPENAQ_API_KEY},
        params={
            "datetime_from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "datetime_to": request_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "limit": 1000,
            "page": 1,
        },
        timeout=30,
    )
    response.raise_for_status()

    results = response.json().get("results", [])
    if not results:
        raise ValueError(f"OpenAQ returned no readings between {start} and {request_end}.")

    rows, rejected = parse_records(results)
    if not rows:
        raise ValueError(
            f"All {len(results)} OpenAQ records were rejected: {dict(rejected)}."
        )

    df = pd.DataFrame(rows, columns=["timestamp", "pm25"])
    df["sensor_id"] = SENSOR_ID
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp")

    latest = df["timestamp"].max()
    age = now - latest
    if age > pd.Timedelta(hours=MAX_DATA_AGE_HOURS):
        raise ValueError(
            f"OpenAQ returned stale data. Latest reading is "
            f"{age.total_seconds() / 3600:.1f} hours old. "
            f"Maximum allowed age: {MAX_DATA_AGE_HOURS} hours."
        )

    if OUTPUT_PATH.exists():
        existing = pd.read_csv(OUTPUT_PATH)
        existing_latest = pd.to_datetime(existing["timestamp"], utc=True).max()
        if latest < existing_latest:
            raise ValueError(
                f"Incoming data is older than stored data. "
                f"Incoming: {latest}, stored: {existing_latest}."
            )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = OUTPUT_PATH.with_suffix(".tmp")
    df.to_csv(temp_path, index=False)
    temp_path.replace(OUTPUT_PATH)

    expected = pd.date_range(df["timestamp"].min(), latest, freq="h")
    print(f"[{now:%Y-%m-%d %H:%M} UTC] Saved {len(df)} Learning Alliance readings "
          f"to {OUTPUT_PATH} | latest {latest} ({age.total_seconds() / 3600:.1f}h old) | "
          f"missing hours: {len(expected.difference(df['timestamp']))} | "
          f"rejected records: {dict(rejected) or 'none'}")
    return df


if __name__ == "__main__":
    try:
        fetch_latest()
    except Exception:
        logging.exception("Learning Alliance data collection failed")
        raise
