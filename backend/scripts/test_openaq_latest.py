
import os
import httpx
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("OPENAQ_API_KEY")
BASE_URL = "https://api.openaq.org/v3"

LOCATIONS = {
    "Gulberg III": (4618814, 13238783),
    "Johar Town": (4566427, 13191315),
    "Model Town": (4568423, 13192746),
    "Civil Secretariat": (4527035, 13153587),
    "Barki": (4515157, 13137726),
}

headers = {"X-API-Key": API_KEY}

with httpx.Client(headers=headers, timeout=30) as client:
    for name, (location_id, sensor_id) in LOCATIONS.items():
        response = client.get(
            f"{BASE_URL}/locations/{location_id}/latest",
            params={"limit": 100},
        )

        print(f"\n{name} | HTTP {response.status_code}")
        response.raise_for_status()

        results = response.json().get("results", [])

        matching = [
            item for item in results
            if item.get("sensorsId") == sensor_id
        ]

        if matching:
            reading = matching[0]
            print("Value:", reading.get("value"))
            print("Sensor:", reading.get("sensorsId"))
            print("Date:", reading.get("datetime"))
        else:
            print("No latest reading found for this PM2.5 sensor")
