"""Hourly collector: store the newest OpenAQ readings in pm25_readings.

Re-fetches the last 48 hours on every run, so readings that OpenAQ
publishes late (or that were missed while the Mac was asleep) still get
stored. Already-stored hours are skipped.

Run hourly by ~/Library/LaunchAgents/com.sheharzad.lahore-smog-readings.plist,
or by hand from the project root:

    python backend/collect_readings.py
"""

import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from database import get_db_connection  # noqa: E402
from services.readings_history import collect, make_client, recent_window  # noqa: E402

LOOKBACK_HOURS = 48


def main():
    started = datetime.now(timezone.utc)

    with get_db_connection() as conn, make_client() as client:
        summary = collect(conn, client, recent_window(LOOKBACK_HOURS))
        total = conn.execute("SELECT COUNT(*) FROM pm25_readings").fetchone()[0]

    added = sum(row["added"] for row in summary)
    failed = [row for row in summary if row["error"]]
    rejected = {f"{row['sensor_id']}": row["rejected"] for row in summary if row.get("rejected")}
    print(f"[{started:%Y-%m-%d %H:%M} UTC] Added {added} new readings "
          f"({total} total). Rejected records: {rejected or 'none'}. Failed sensors: "
          f"{', '.join(str(r['sensor_id']) for r in failed) or 'none'}")

    if failed:
        for row in failed:
            print(f"  sensor {row['sensor_id']}: {row['error']}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.basicConfig(level=logging.ERROR)
        logging.exception("Readings collection failed")
        raise
