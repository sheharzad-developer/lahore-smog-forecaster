"""Audit data quality for the most promising Lahore PM2.5 sensors.

Downloads each sensor's full hourly history and reports coverage,
gaps and freshness so the best training sensor can be chosen.

Run from the project root:

    python ml/src/audit_top_sensors.py
"""

import os
import time

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv("ml/.env")

API_KEY = os.getenv("OPENAQ_API_KEY")
BASE_URL = "https://api.openaq.org/v3"

if not API_KEY:
    raise ValueError("OPENAQ_API_KEY is missing from ml/.env")

HEADERS = {"X-API-Key": API_KEY}

SENSORS = [
    (4515157, "Barki, Lahore", 13137726),
    (4527035, "Civil Secretariat", 13153587),
    (4527173, "Learning Alliance Intl. DHA", 13154528),
    (4527306, "Foot & Mouth Disease Research Centre", 13155469),
    (4527402, "HBFC Society, DHA Phase 5", 13156083),
]

START = "2025-05-24T00:00:00Z"
END = "2026-11-28T00:00:00Z"

OUTPUT_PATH = "ml/data/sensor_audit.csv"

# OpenAQ allows about 60 requests per minute
REQUEST_DELAY_SECONDS = 1.1


def fetch_sensor(sensor_id):
    """Download every hourly reading for one sensor, page by page."""
    records = []
    page = 1

    while True:
        response = requests.get(
            f"{BASE_URL}/sensors/{sensor_id}/hours",
            headers=HEADERS,
            params={
                "datetime_from": START,
                "datetime_to": END,
                "limit": 1000,
                "page": page,
            },
            timeout=60,
        )
        response.raise_for_status()

        batch = response.json().get("results", [])
        records.extend(batch)
        print(f"  Sensor {sensor_id}: page {page}, {len(records)} records")

        if len(batch) < 1000:
            break

        page += 1
        time.sleep(REQUEST_DELAY_SECONDS)

    df = pd.DataFrame({
        "timestamp": [r["period"]["datetimeFrom"]["utc"] for r in records],
        "pm25": [r["value"] for r in records],
    })

    if not df.empty:
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.sort_values("timestamp").reset_index(drop=True)

    return df


def longest_continuous_hours(timestamps):
    """Length of the longest run of back-to-back hourly readings."""
    gaps = timestamps.diff()  # first row is NaT, which starts a new run
    run_ids = (gaps != pd.Timedelta(hours=1)).cumsum()
    return int(timestamps.groupby(run_ids).size().max())


results = []
now = pd.Timestamp.now(tz="UTC")

for location_id, name, sensor_id in SENSORS:
    print(f"\nAuditing {name} ({sensor_id})")

    try:
        df = fetch_sensor(sensor_id)

        if df.empty:
            print("  No readings found.")
            continue

        duplicates = int(df["timestamp"].duplicated().sum())
        unique_times = df["timestamp"].drop_duplicates().reset_index(drop=True)

        expected = pd.date_range(
            start=unique_times.min(),
            end=unique_times.max(),
            freq="h",
        )
        missing = expected.difference(unique_times)

        results.append({
            "location_id": location_id,
            "location_name": name,
            "sensor_id": sensor_id,
            "first_reading": unique_times.min(),
            "last_reading": unique_times.max(),
            "readings": len(unique_times),
            "expected_hours": len(expected),
            "missing_hours": len(missing),
            "coverage_pct": round(len(unique_times) / len(expected) * 100, 2),
            "longest_segment_hours": longest_continuous_hours(unique_times),
            "latest_age_hours": round(
                (now - unique_times.max()).total_seconds() / 3600, 2
            ),
            "duplicates": duplicates,
            "null_values": int(df["pm25"].isna().sum()),
            "negative_values": int((df["pm25"] < 0).sum()),
        })

    except requests.RequestException as error:
        print(f"  Error auditing sensor {sensor_id}: {error}")

    time.sleep(REQUEST_DELAY_SECONDS)

if not results:
    raise SystemExit("No sensors could be audited.")

audit = pd.DataFrame(results).sort_values(
    "coverage_pct", ascending=False
).reset_index(drop=True)

audit.to_csv(OUTPUT_PATH, index=False)

print("\n========== SENSOR AUDIT ==========")
print(
    audit[[
        "location_name",
        "sensor_id",
        "readings",
        "missing_hours",
        "coverage_pct",
        "longest_segment_hours",
        "latest_age_hours",
        "duplicates",
        "null_values",
        "negative_values",
    ]].to_string(index=False)
)
print(f"\nSaved results to {OUTPUT_PATH}")
