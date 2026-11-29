"""Read-only check of PM2.5 readings that are exactly 0.

Shows each zero with the readings just before and after it (same sensor),
to judge whether it is plausible or a sensor glitch.

Run from the backend folder:

    python zero_readings_report.py
"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")
conn = psycopg.connect(os.environ["DATABASE_URL"])

sql = """
WITH readings AS (
    SELECT
        station_id,
        sensor_id,
        measured_at,
        pm25,
        LAG(pm25) OVER (
            PARTITION BY sensor_id
            ORDER BY measured_at
        ) AS previous_pm25,
        LAG(measured_at) OVER (
            PARTITION BY sensor_id
            ORDER BY measured_at
        ) AS previous_time,
        LEAD(pm25) OVER (
            PARTITION BY sensor_id
            ORDER BY measured_at
        ) AS next_pm25,
        LEAD(measured_at) OVER (
            PARTITION BY sensor_id
            ORDER BY measured_at
        ) AS next_time
    FROM pm25_readings
)
SELECT
    station_id,
    sensor_id,
    measured_at,
    previous_pm25,
    previous_time,
    pm25 AS zero_value,
    next_pm25,
    next_time
FROM readings
WHERE pm25 = 0
ORDER BY measured_at, station_id;
"""


def hours_between(a, b):
    return None if a is None or b is None else round((b - a).total_seconds() / 3600)


try:
    with conn.cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()

    print(f"\nZERO PM2.5 READINGS: {len(rows)}\n")
    print(f"{'Station':<8}{'Sensor':<10}{'Zero at (Lahore time)':<24}"
          f"{'Before':>8}{'gap':>6}{'After':>8}{'gap':>6}")
    print("-" * 70)

    for station, sensor, at, prev, prev_t, _, nxt, next_t in rows:
        before_gap = hours_between(prev_t, at)
        after_gap = hours_between(at, next_t)
        print(f"{station:<8}{sensor:<10}{at:%Y-%m-%d %H:%M}{'':<8}"
              f"{prev if prev is not None else '-':>8}{(str(before_gap) + 'h') if before_gap is not None else '-':>6}"
              f"{nxt if nxt is not None else '-':>8}{(str(after_gap) + 'h') if after_gap is not None else '-':>6}")
finally:
    conn.close()
