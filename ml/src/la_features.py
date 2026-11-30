"""Feature and target construction for the Learning Alliance pipeline.

All features use exact hourly timestamps (never row shifts), so missing
hours produce missing features instead of silently wrong values.
Every feature at time t uses only readings at or before t; targets use
the exact reading at t + horizon.
"""

import numpy as np
import pandas as pd

LOCAL_TZ = "Asia/Karachi"
HORIZONS = [24, 48, 72]

# The 14 features used by the original models
BASE_FEATURES = [
    "pm25",
    "pm25_lag_1",
    "pm25_lag_3",
    "pm25_lag_6",
    "pm25_lag_24",
    "pm25_rolling_3h",
    "pm25_rolling_6h",
    "pm25_rolling_24h",
    "hour_sin",
    "hour_cos",
    "day_of_week_sin",
    "day_of_week_cos",
    "month_sin",
    "month_cos",
]

# Extra past-only features tested in the experiments
EXTENDED_FEATURES = BASE_FEATURES + [
    "pm25_change_1h",       # pm25 - pm25_lag_1
    "pm25_change_24h",      # pm25 - pm25_lag_24
    "pm25_rolling_72h",     # mean of the previous 72 hours
    "pm25_rolling_168h",    # mean of the previous week
    "pm25_rolling_std_24h", # volatility over the previous 24 hours
]

# Longer windows tolerate some missing hours (but never use future data)
LONG_WINDOW_MIN_COVERAGE = 0.75


def hourly_series(readings: pd.DataFrame) -> pd.Series:
    """Validate readings and return PM2.5 on a complete hourly UTC grid.

    Missing hours become NaN so window calculations stay exact.
    """
    if not {"timestamp", "pm25"}.issubset(readings.columns):
        raise ValueError("Readings must contain timestamp and pm25 columns.")

    df = readings[["timestamp", "pm25"]].copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    df["pm25"] = pd.to_numeric(df["pm25"], errors="coerce")

    if df.isna().any().any():
        raise ValueError("Readings contain invalid timestamps or PM2.5 values.")
    if (df["pm25"] < 0).any():
        raise ValueError("PM2.5 readings cannot be negative.")
    if df["timestamp"].duplicated().any():
        raise ValueError("Duplicate timestamps found in readings.")
    if (df["timestamp"] != df["timestamp"].dt.floor("h")).any():
        raise ValueError("Timestamps must be on the hour.")

    series = df.set_index("timestamp")["pm25"].sort_index()
    grid = pd.date_range(series.index.min(), series.index.max(), freq="h")
    return series.reindex(grid)


def _past_mean(grid: pd.Series, window: int, min_periods: int) -> pd.Series:
    """Mean of the `window` hours strictly before each timestamp."""
    return grid.shift(1).rolling(window, min_periods=min_periods).mean()


def build_features(readings: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """Return one row per observed hour with all features and targets.

    `grid.shift(n)` is safe here because `grid` is a complete hourly
    index, so shifting by n rows is exactly n hours.
    """
    grid = hourly_series(readings)

    out = pd.DataFrame(index=grid.index)
    out["pm25"] = grid

    for lag in [1, 3, 6, 24]:
        out[f"pm25_lag_{lag}"] = grid.shift(lag)

    # Short windows must be complete, matching the original pipeline
    for window in [3, 6, 24]:
        out[f"pm25_rolling_{window}h"] = _past_mean(grid, window, window)

    for window in [72, 168]:
        min_periods = int(window * LONG_WINDOW_MIN_COVERAGE)
        out[f"pm25_rolling_{window}h"] = _past_mean(grid, window, min_periods)

    out["pm25_rolling_std_24h"] = grid.shift(1).rolling(24, min_periods=24).std()
    out["pm25_change_1h"] = out["pm25"] - out["pm25_lag_1"]
    out["pm25_change_24h"] = out["pm25"] - out["pm25_lag_24"]

    local = out.index.tz_convert(LOCAL_TZ)
    out["hour_sin"] = np.sin(2 * np.pi * local.hour / 24)
    out["hour_cos"] = np.cos(2 * np.pi * local.hour / 24)
    out["day_of_week_sin"] = np.sin(2 * np.pi * local.day_of_week / 7)
    out["day_of_week_cos"] = np.cos(2 * np.pi * local.day_of_week / 7)
    out["month_sin"] = np.sin(2 * np.pi * (local.month - 1) / 12)
    out["month_cos"] = np.cos(2 * np.pi * (local.month - 1) / 12)

    for horizon in horizons:
        out[f"pm25_future_{horizon}h"] = grid.shift(-horizon)

    # Keep only hours that were actually observed
    out = out[out["pm25"].notna()]
    out.index.name = "timestamp"
    return out.reset_index()
