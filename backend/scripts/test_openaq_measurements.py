
import os
import httpx
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("OPENAQ_API_KEY")
BASE_URL = "https://api.openaq.org/v3"

SENSORS = {
    "Gulberg III": 13238783,
    "Johar Town": 13191315,
    "Model Town": 13192746,
    "Civil Secretariat": 13153587,
    "Barki": 13137726,
}

headers = {"X-API-Key": API_KEY}

with httpx.Client(headers=headers, timeout=30) as client:
    for station, sensor_id in SENSORS.items():
        response = client.get(
            f"{BASE_URL}/sensors/{sensor_id}/measurements",
            params={"limit": 1, "order_by": "datetime", "sort_order": "desc"},
        )

        print(f"\n{station} | HTTP {response.status_code}")
        response.raise_for_status()

        results = response.json().get("results", [])

        if results:
            reading = results[0]
            print("Value:", reading.get("value"))
            print("Unit:", reading.get("parameter", {}).get("units"))
            print("Date:", reading.get("period", {}).get("datetimeFrom"))
        else:
            print("No measurements returned")
