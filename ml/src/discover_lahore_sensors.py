"""List every OpenAQ PM2.5 sensor around Lahore with its history and freshness.

Run from the project root:

    python ml/src/discover_lahore_sensors.py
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

PARAMS = {
    "coordinates": "31.5204,74.3587",
    "radius": 25000,
    "parameters_id": 2,
    "limit": 1000,
    "page": 1,
}

OUTPUT_PATH = "ml/data/lahore_pm25_sensors.csv"

# A sensor counts as "recent" if its last reading is at most this old
RECENT_HOURS = 6

# OpenAQ allows about 60 requests per minute
REQUEST_DELAY_SECONDS = 1.1


def get_json(url, params=None):
    """GET with one retry if OpenAQ rate-limits us."""
    for attempt in range(2):
        response = requests.get(url, headers=HEADERS, params=params, timeout=30)

        if response.status_code == 429 and attempt == 0:
            time.sleep(60)
            continue

        response.raise_for_status()
        return response.json()


locations = get_json(f"{BASE_URL}/locations", PARAMS).get("results", [])
print(f"Found {len(locations)} locations. Checking PM2.5 sensors...")

now = pd.Timestamp.now(tz="UTC")
candidates = []

for index, location in enumerate(locations, start=1):
    location_id = location["id"]

    try:
        sensors = get_json(
            f"{BASE_URL}/locations/{location_id}/sensors"
        ).get("results", [])

        for sensor in sensors:
            if sensor.get("parameter", {}).get("name") != "pm25":
                continue

            first = (sensor.get("datetimeFirst") or {}).get("utc")
            last = (sensor.get("datetimeLast") or {}).get("utc")

            if not first or not last:
                continue

            candidates.append({
                "location_id": location_id,
                "location_name": location.get("name"),
                "sensor_id": sensor["id"],
                "first_measurement": first,
                "last_measurement": last,
            })

    except requests.RequestException as error:
        print(f"Skipping location {location_id}: {error}")

    print(f"  checked {index}/{len(locations)}", end="\r")
    time.sleep(REQUEST_DELAY_SECONDS)

print()

df = pd.DataFrame(candidates)

if df.empty:
    raise SystemExit("No PM2.5 sensors with measurements were found.")

df["first_measurement"] = pd.to_datetime(df["first_measurement"], utc=True)
df["last_measurement"] = pd.to_datetime(df["last_measurement"], utc=True)

df["history_days"] = (
    (df["last_measurement"] - df["first_measurement"]).dt.total_seconds()
    / 86400
).round(1)

df["latest_age_hours"] = (
    (now - df["last_measurement"]).dt.total_seconds() / 3600
).round(1)

df["is_recent"] = df["latest_age_hours"] <= RECENT_HOURS

# Active sensors first, then the longest history
df = df.sort_values(
    ["is_recent", "history_days"],
    ascending=[False, False],
).reset_index(drop=True)

df.to_csv(OUTPUT_PATH, index=False)

print(f"PM2.5 sensors found: {len(df)}")
print(f"Reporting within {RECENT_HOURS} hours: {df['is_recent'].sum()}")
print()
print(
    df[[
        "location_id",
        "location_name",
        "sensor_id",
        "first_measurement",
        "last_measurement",
        "history_days",
        "latest_age_hours",
        "is_recent",
    ]].head(25).to_string(index=False)
)
print(f"\nSaved full list: {OUTPUT_PATH}")
