"""Read-only summary of stored PM2.5 readings, per station and sensor.

Run from the backend folder:

    python data_quality_report.py
"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

# Explicit path: works from any folder (a bare load_dotenv() fails when
# the code is piped in through stdin, e.g. python - <<'PY')
load_dotenv(Path(__file__).resolve().parent / ".env")

conn = psycopg.connect(os.environ["DATABASE_URL"])

query = """
SELECT
    s.id AS station_id,
    s.name AS station_name,
    r.sensor_id,
    COUNT(*) AS total_readings,
    COUNT(DISTINCT DATE(r.measured_at)) AS days_with_data,
    MIN(r.measured_at) AS first_reading,
    MAX(r.measured_at) AS latest_reading,
    ROUND(AVG(r.pm25)::numeric, 2) AS average_pm25,
    MIN(r.pm25) AS minimum_pm25,
    MAX(r.pm25) AS maximum_pm25
FROM pm25_readings r
JOIN stations s ON s.id = r.station_id
GROUP BY s.id, s.name, r.sensor_id
ORDER BY s.id, r.sensor_id;
"""

with conn.cursor() as cur:
    cur.execute(query)
    rows = cur.fetchall()

    print("\nHISTORICAL DATA QUALITY REPORT\n")
    for row in rows:
        print("-" * 70)
        print(f"Station:          {row[0]} - {row[1]}")
        print(f"Sensor ID:        {row[2]}")
        print(f"Total readings:   {row[3]}")
        print(f"Days with data:   {row[4]}")
        print(f"First reading:    {row[5]}")
        print(f"Latest reading:   {row[6]}")
        print(f"Average PM2.5:    {row[7]}")
        print(f"Minimum PM2.5:    {row[8]}")
        print(f"Maximum PM2.5:    {row[9]}")

conn.close()
