import requests
from collect_data import BASE_URL, OPENAQ_API_KEY

# "Johar Town B LHE" (OpenAQ location 6135377), PM2.5 sensor.
# The previous ID, 16034745, isn't attached to any Johar Town location
# and OpenAQ returns 500 Internal Server Error for it.
SENSOR_ID = 14671552

url = f"{BASE_URL}/sensors/{SENSOR_ID}"

response = requests.get(
    url,
    headers={"X-API-Key": OPENAQ_API_KEY},
    timeout=30,
)

response.raise_for_status()

results = response.json().get("results", [])

if not results:
    raise SystemExit(f"OpenAQ returned no metadata for sensor {SENSOR_ID}.")

sensor = results[0]
parameter = sensor.get("parameter", {})

print("Johar Town sensor metadata:")
print("Sensor ID:        ", sensor.get("id"))
print("Name:             ", sensor.get("name"))
print("Parameter:        ", parameter.get("name"), parameter.get("units"))
print("First measurement:", (sensor.get("datetimeFirst") or {}).get("utc"))
print("Last measurement: ", (sensor.get("datetimeLast") or {}).get("utc"))
print("Latest value:     ", (sensor.get("latest") or {}).get("value"))
print(sensor)
