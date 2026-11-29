"""Forecast error broken down by actual PM2.5 concentration.

Low-cost sensors are least reliable at low concentrations (AirGradient
sensors report 0 in very clean air), so an overall MAE can hide how a
model behaves there. This splits the error by the *actual* value.
"""

import numpy as np
import pandas as pd

# (label, lower bound inclusive, upper bound exclusive) in µg/m³
CONCENTRATION_BANDS = [
    ("very low (<12)", 0, 12),
    ("low (12-35)", 12, 35),
    ("moderate (35-75)", 35, 75),
    ("high (75-150)", 75, 150),
    ("very high (>=150)", 150, np.inf),
]


def concentration_band_errors(actual, predicted, persistence, group_by=None) -> pd.DataFrame:
    """MAE of the model and of persistence within each concentration band.

    By default rows are grouped by the ACTUAL value. Pass group_by (e.g. the
    current reading at forecast time) to group by that instead. Note that
    grouping by the actual value makes any imperfect forecaster look biased
    high in the low bands, so compare model_bias with persistence_bias.

    Bands with no rows are kept (rows = 0, errors = NaN) so it is visible
    that a band was not represented in the evaluation period.
    """
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    persistence = np.asarray(persistence, dtype=float)
    key = actual if group_by is None else np.asarray(group_by, dtype=float)

    rows = []
    for label, low, high in CONCENTRATION_BANDS:
        mask = (key >= low) & (key < high)
        n = int(mask.sum())
        model_mae = float(np.mean(np.abs(actual[mask] - predicted[mask]))) if n else np.nan
        persistence_mae = float(np.mean(np.abs(actual[mask] - persistence[mask]))) if n else np.nan
        bias = float(np.mean(predicted[mask] - actual[mask])) if n else np.nan
        persistence_bias = float(np.mean(persistence[mask] - actual[mask])) if n else np.nan
        rows.append({
            "band": label,
            "rows": n,
            "model_mae": model_mae,
            "persistence_mae": persistence_mae,
            "improvement_pct": (1 - model_mae / persistence_mae) * 100
            if n and persistence_mae > 0 else np.nan,
            "model_bias": bias,  # positive = model over-predicts
            "persistence_bias": persistence_bias,
        })
    return pd.DataFrame(rows)


def print_band_errors(table: pd.DataFrame, title: str) -> None:
    print(f"\n{title}")
    print(table.round(2).to_string(index=False))
