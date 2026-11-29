"""Validation of OpenAQ PM2.5 records before they are stored.

Shared by every path that stores OpenAQ data:
- backend/services/readings_history.py   (pm25_readings table)
- backend/services/openaq.py             (latest reading per station)
- ml/src/fetch_learning_alliance_latest.py (live forecast CSV)

Rejected records are never stored and never altered; they are counted
by reason so problems at the provider are visible instead of silent.
Zero is a valid value and is accepted.
"""

import logging
import math
from collections import Counter
from datetime import datetime

# OpenAQ writes micrograms per cubic metre with the micro sign (U+00B5);
# the Greek letter mu (U+03BC) looks identical, so accept both spellings.
ACCEPTED_UNITS = frozenset({"µg/m³", "μg/m³"})

REJECTION_REASONS = (
    "missing_value",
    "non_numeric_value",
    "negative_value",
    "non_finite_value",
    "missing_timestamp",
    "unexpected_unit",
)

logger = logging.getLogger("lahore_api")


def check_value_and_unit(value, unit) -> tuple[float | None, str | None]:
    """Return (pm25, None) if valid, or (None, rejection reason)."""
    if unit not in ACCEPTED_UNITS:
        return None, "unexpected_unit"
    if value is None:
        return None, "missing_value"
    if isinstance(value, bool):
        return None, "non_numeric_value"
    try:
        pm25 = float(value)
    except (TypeError, ValueError):
        return None, "non_numeric_value"
    if pm25 != pm25:  # NaN
        return None, "non_numeric_value"
    if math.isinf(pm25):  # +inf or -inf; a REAL column would store "Infinity"
        return None, "non_finite_value"
    if pm25 < 0:
        return None, "negative_value"
    return pm25, None


def validate_hourly_record(item: dict) -> tuple[tuple[datetime, float] | None, str | None]:
    """Validate one record from /sensors/{id}/hours.

    Returns ((hour start UTC, pm25), None) or (None, rejection reason).
    """
    unit = (item.get("parameter") or {}).get("units")
    pm25, reason = check_value_and_unit(item.get("value"), unit)
    if reason:
        return None, reason

    hour = ((item.get("period") or {}).get("datetimeFrom") or {}).get("utc")
    if not hour:
        return None, "missing_timestamp"

    return (datetime.fromisoformat(hour.replace("Z", "+00:00")), pm25), None


def log_rejections(rejected: Counter, context: str) -> None:
    """Log a one-line warning if any records were rejected."""
    if rejected:
        details = ", ".join(f"{reason}={count}" for reason, count in sorted(rejected.items()))
        logger.warning("Rejected %d OpenAQ record(s) for %s: %s",
                       sum(rejected.values()), context, details)
