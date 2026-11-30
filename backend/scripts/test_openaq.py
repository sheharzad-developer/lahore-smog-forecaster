import os

import httpx
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("OPENAQ_API_KEY")

if not api_key:
    raise RuntimeError("OPENAQ_API_KEY is missing from .env")

response = httpx.get(
    "https://api.openaq.org/v3/locations",
    params={
        "coordinates": "31.5204,74.3587",
        "radius": 25000,
        "limit": 100,
    },
    headers={"X-API-Key": api_key},
    timeout=30.0,
)

print("HTTP status:", response.status_code)
response.raise_for_status()

data = response.json()
locations = data.get("results", [])

print("Locations found:", len(locations))

for location in locations:
    print(
        location.get("id"),
        location.get("name"),
        location.get("locality"),
    )
