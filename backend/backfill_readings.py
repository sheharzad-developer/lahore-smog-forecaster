"""One-off backfill: load hourly PM2.5 history from OpenAQ into pm25_readings.

Safe to re-run: hours already stored are skipped.

Run from the project root:

    python backend/backfill_readings.py                # from 2025-06-01
    python backend/backfill_readings.py 2026-01-01     # from a given date
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from database import get_db_connection  # noqa: E402
from services.readings_history import collect, make_client  # noqa: E402

DEFAULT_START = "2025-06-01"


def main():
    start = datetime.fromisoformat(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_START)
    start = start.replace(tzinfo=timezone.utc)
    print(f"Backfilling from {start:%Y-%m-%d} (UTC) to now...")

    with get_db_connection() as conn, make_client() as client:
        summary = collect(conn, client, start)

        for row in summary:
            status = f"ERROR: {row['error']}" if row["error"] else "ok"
            rejected = ", ".join(f"{k}={v}" for k, v in sorted(row["rejected"].items())) or "none"
            print(f"  station {row['station_id']} (sensor {row['sensor_id']}): "
                  f"fetched {row['fetched']}, added {row['added']}, rejected {rejected} - {status}")

        total = conn.execute("SELECT COUNT(*) FROM pm25_readings").fetchone()[0]
        print(f"pm25_readings now holds {total} rows.")

    if any(row["error"] for row in summary):
        sys.exit(1)


if __name__ == "__main__":
    main()
