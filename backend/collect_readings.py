"""Hourly collector: store the newest OpenAQ readings in pm25_readings.

Re-fetches the last 48 hours on every run, so readings that OpenAQ
publishes late (or that were missed while the Mac was asleep) still get
stored. Already-stored hours are skipped. Temporary OpenAQ failures are
retried (services/readings_history.py).

Each run prints one summary line, and appends one JSON record to
logs/collector-runs.jsonl (also when it adds nothing or fails), so it is
always possible to see when the collector last ran and what happened.

Run hourly by ~/Library/LaunchAgents/com.sheharzad.lahore-smog-readings.plist,
or by hand from the project root:

    python backend/collect_readings.py
"""

import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from database import get_db_connection  # noqa: E402
from services.readings_history import collect, make_client, recent_window  # noqa: E402

LOOKBACK_HOURS = 48
RUNS_LOG = Path(__file__).resolve().parents[1] / "logs" / "collector-runs.jsonl"


def run_record(started: datetime, duration: float, summary: list[dict],
               total: int | None, error: str | None = None) -> dict:
    """One JSON-serialisable record describing a collector run."""
    failed = [row for row in summary if row["error"]]
    return {
        "started_at": started.isoformat(),
        "duration_seconds": round(duration, 1),
        "ok": error is None and not failed,
        "added": sum(row["added"] for row in summary),
        "total_rows": total,
        "failed_sensors": [row["sensor_id"] for row in failed],
        "error": error,
        "sensors": summary,
    }


def summary_line(record: dict) -> str:
    started = datetime.fromisoformat(record["started_at"])
    rejected = {str(r["sensor_id"]): r["rejected"] for r in record["sensors"] if r["rejected"]}
    return (f"[{started:%Y-%m-%d %H:%M} UTC] Added {record['added']} new readings "
            f"({record['total_rows']} total) in {record['duration_seconds']}s. "
            f"Rejected records: {rejected or 'none'}. Failed sensors: "
            f"{', '.join(str(s) for s in record['failed_sensors']) or 'none'}")


def failure_lines(summary: list[dict]) -> list[str]:
    """One line per kind of failure, with the sensors affected and what to do."""
    by_kind: dict[str, list[dict]] = {}
    for row in summary:
        if row["error"]:
            by_kind.setdefault(row["error_kind"] or "unexpected", []).append(row)
    lines = []
    for kind, rows in by_kind.items():
        first = next((r for r in rows if not r["error"].startswith("skipped")), rows[0])
        sensors = ", ".join(str(r["sensor_id"]) for r in rows)
        lines.append(f"FAILED ({kind}) sensors {sensors}: {first['error']}. "
                     f"{first['error_hint'] or ''}".rstrip())
    return lines


def append_run(record: dict, path: Path | None = None) -> None:
    path = path or RUNS_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(record, default=str) + "\n")


def main() -> int:
    logging.basicConfig(level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")
    started = datetime.now(timezone.utc)
    clock = time.monotonic()
    summary, total, error = [], None, None

    try:
        with get_db_connection() as conn, make_client() as client:
            summary = collect(conn, client, recent_window(LOOKBACK_HOURS))
            total = conn.execute("SELECT COUNT(*) FROM pm25_readings").fetchone()[0]
    except Exception as exc:  # the database or the client could not be set up
        logging.exception("Readings collection failed")
        error = f"{type(exc).__name__}: {exc}"

    record = run_record(started, time.monotonic() - clock, summary, total, error)
    append_run(record)
    print(summary_line(record), flush=True)
    for line in failure_lines(summary):
        print(line, file=sys.stderr)
    if error:
        print(f"FAILED (run): {error}", file=sys.stderr)
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
