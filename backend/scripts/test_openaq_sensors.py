
import os
import httpx
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("OPENAQ_API_KEY")
BASE_URL = "https://api.openaq.org/v3"

if not API_KEY:
    raise RuntimeError("OPENAQ_API_KEY is missing")

headers = {"X-API-Key": API_KEY}

# Check selected Lahore locations
location_ids = [
    4618814,  # Gulberg III
    4566427,  # Johar Town
    4568423,  # Model Town
    4527035,  # Civil Secretariat
    4515157,  # Barki
]

with httpx.Client(headers=headers, timeout=30) as client:
    for location_id in location_ids:
        response = client.get(
            f"{BASE_URL}/locations/{location_id}/sensors"
        )

        print(f"\nLocation ID: {location_id}")
        print("HTTP status:", response.status_code)

        response.raise_for_status()

        for sensor in response.json().get("results", []):
            parameter = sensor.get("parameter", {})
            if parameter.get("name") == "pm25":
                print({
                    "sensor_id": sensor.get("id"),
                    "parameter": parameter.get("name"),
                    "units": parameter.get("units"),
                })
