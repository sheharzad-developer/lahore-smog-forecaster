"""Investigation: why do the models over-predict in clean air?

Uses the same walk-forward monthly folds as model selection, on
PRE-TEST data only. Nothing is saved except a report; no deployed model
is retrained or replaced and the test sets are not touched.

Two groupings are reported because they answer different questions:
- by ACTUAL PM2.5 (what the test-period band report used). Any imperfect
  forecaster looks like it over-predicts when the outcome turns out low,
  so the model is always compared with persistence's bias there.
- by CURRENT PM2.5 at forecast time: "the air is clean now, how good is
  the forecast?" This is what a dashboard user experiences.

Feature variants test whether the calendar features drive the bias:
  selected   - the deployed configuration (extended features)
  no_month   - without month_sin / month_cos
  no_calendar - without month and day-of-week features

Run from the project root:

    python ml/src/investigate_low_bias.py
"""

from pathlib import Path

import numpy as np
import pandas as pd

from error_bands import CONCENTRATION_BANDS
from la_experiments import FOLD_MONTHS, load_pretest_rows, model_factories
from la_features import EXTENDED_FEATURES
from station_pipeline import load_features, split_masks

OUTPUT = Path(__file__).resolve().parents[2] / "ml/reports/low_concentration_investigation.csv"

MONTH = ["month_sin", "month_cos"]
WEEKDAY = ["day_of_week_sin", "day_of_week_cos"]
VARIANTS = {
    "selected": EXTENDED_FEATURES,
    "no_month": [f for f in EXTENDED_FEATURES if f not in MONTH],
    "no_calendar": [f for f in EXTENDED_FEATURES if f not in MONTH + WEEKDAY],
}

# The deployed configurations (all use the extended feature set)
CASES = [
    ("DHA", 24, "random_forest", "change"),
    ("Model Town", 24, "hgb_regularized", "change"),
    ("Model Town", 48, "hgb_original", "change"),
]


def pretest_rows(station):
    if station == "DHA":
        return load_pretest_rows()
    features = load_features("model_town")
    masks = split_masks(features)
    return features[masks["train"] | masks["validation"]].reset_index(drop=True)


def walk_forward_predictions(rows, horizon, model_name, mode, features):
    """Out-of-fold predictions for every fold row (Nov 2025 - Aug 2026)."""
    target = f"pm25_future_{horizon}h"
    make = model_factories()[model_name]
    parts = []
    for fold_start in FOLD_MONTHS:
        fold_end = fold_start + pd.offsets.MonthBegin(1)
        train = rows[rows["timestamp"] + pd.Timedelta(hours=horizon) < fold_start]
        test = rows[(rows["timestamp"] >= fold_start) & (rows["timestamp"] < fold_end)]
        # same rows for every variant: require all extended features
        train = train.dropna(subset=EXTENDED_FEATURES + [target])
        test = test.dropna(subset=EXTENDED_FEATURES + [target])
        if len(train) < 1000 or len(test) < 100:
            continue
        y = train[target] - train["pm25"] if mode == "change" else train[target]
        pred = make().fit(train[features], y).predict(test[features])
        if mode == "change":
            pred = pred + test["pm25"].to_numpy()
        parts.append(pd.DataFrame({
            "actual": test[target].to_numpy(),
            "current": test["pm25"].to_numpy(),
            "pred": np.clip(pred, 0, None),
        }))
    return pd.concat(parts, ignore_index=True)


def band_table(df, group_by):
    rows = []
    for label, low, high in CONCENTRATION_BANDS:
        d = df[(df[group_by] >= low) & (df[group_by] < high)]
        if d.empty:
            continue
        model_mae = (d.pred - d.actual).abs().mean()
        pers_mae = (d.current - d.actual).abs().mean()
        rows.append({
            "band": label, "rows": len(d),
            "model_mae": model_mae, "persistence_mae": pers_mae,
            "improvement_pct": (1 - model_mae / pers_mae) * 100,
            "model_bias": (d.pred - d.actual).mean(),
            "persistence_bias": (d.current - d.actual).mean(),
        })
    return pd.DataFrame(rows)


def main():
    records = []
    pd.set_option("display.width", 200)

    for station, horizon, model_name, mode in CASES:
        rows = pretest_rows(station)
        print(f"\n################ {station} {horizon}h ({model_name}, {mode}) ################")

        for variant, features in VARIANTS.items():
            preds = walk_forward_predictions(rows, horizon, model_name, mode, features)
            overall = (1 - (preds.pred - preds.actual).abs().mean()
                       / (preds.current - preds.actual).abs().mean()) * 100

            for group_by in ["actual", "current"]:
                table = band_table(preds, group_by)
                records.append(table.assign(station=station, horizon=horizon,
                                            variant=variant, grouped_by=group_by,
                                            overall_improvement_pct=overall))
                if variant == "selected" or group_by == "current":
                    print(f"\n-- {variant} | grouped by {group_by.upper()} PM2.5 | "
                          f"overall walk-forward improvement {overall:+.2f}% ({len(preds)} rows)")
                    print(table.round(1).to_string(index=False))

    report = pd.concat(records)
    report.to_csv(OUTPUT, index=False)
    print(f"\nSaved {OUTPUT}")


if __name__ == "__main__":
    main()
