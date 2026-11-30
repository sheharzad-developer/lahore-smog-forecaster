"""Error-by-concentration report for the existing saved models.

Loads the already-trained models and predicts on exactly the same test
rows as their original evaluation. Nothing is retrained, no model or
metadata file is changed, and existing reports are not overwritten:
results go to a new file, ml/reports/error_by_concentration.csv.

This is descriptive reporting only; it must not be used to choose or
tune models (the test periods have already been evaluated).

Run from the project root:

    python ml/src/report_error_bands.py
"""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from error_bands import concentration_band_errors, print_band_errors
from la_features import BASE_FEATURES, EXTENDED_FEATURES, HORIZONS, build_features
from station_pipeline import load_features, paths, split_masks

ROOT = Path(__file__).resolve().parents[2]
OUTPUT_PATH = ROOT / "ml/reports/error_by_concentration.csv"


def dha_v2_test_sets():
    """Same rows as la_evaluate_test.py (v2 and v1 inputs present)."""
    meta = json.loads((ROOT / "ml/models/learning_alliance_v2_metadata.json").read_text())
    features = build_features(pd.read_csv(ROOT / "ml/data/raw/learning_alliance_pm25.csv"))
    test_times = set(pd.to_datetime(
        pd.read_csv(ROOT / "ml/data/processed/learning_alliance_test.csv")["timestamp"], utc=True))
    test = features[features["timestamp"].isin(test_times)]

    for horizon in HORIZONS:
        info = meta["horizons"][str(horizon)]
        target = f"pm25_future_{horizon}h"
        data = test.dropna(subset=EXTENDED_FEATURES + BASE_FEATURES + [target])
        model = joblib.load(ROOT / "ml/models" / info["model_file"])
        pred = model.predict(data[EXTENDED_FEATURES])
        if info["target_mode"] == "change":
            pred = pred + data["pm25"].to_numpy()
        yield ("DHA (Learning Alliance) v2", horizon, info["available"],
               data[target].to_numpy(), np.clip(pred, 0, None), data["pm25"].to_numpy())


def model_town_test_sets():
    """Same rows as station_pipeline.evaluate()."""
    meta = json.loads(paths("model_town")["metadata"].read_text())
    features = load_features("model_town")
    test = features[split_masks(features)["test"]]

    for horizon in HORIZONS:
        info = meta["horizons"][str(horizon)]
        if "model_file" not in info:
            continue
        target = f"pm25_future_{horizon}h"
        data = test.dropna(subset=info["features"] + [target])
        model = joblib.load(ROOT / "ml/models" / info["model_file"])
        pred = model.predict(data[info["features"]])
        if info["target_mode"] == "change":
            pred = pred + data["pm25"].to_numpy()
        yield ("Model Town v2", horizon, info["available"],
               data[target].to_numpy(), np.clip(pred, 0, None), data["pm25"].to_numpy())


def main():
    tables = []
    for source in (dha_v2_test_sets, model_town_test_sets):
        for model_name, horizon, available, actual, pred, persistence in source():
            status = "available" if available else "unavailable on dashboard"
            # persistence's forecast IS the current reading, so it doubles as
            # "PM2.5 at forecast time" for the second grouping
            for grouped_by, key in [("actual", None), ("current", persistence)]:
                table = concentration_band_errors(actual, pred, persistence, group_by=key)
                print_band_errors(table, f"===== {model_name} · {horizon}h ({status}) · "
                                         f"grouped by {grouped_by.upper()} PM2.5 · {len(actual)} test rows =====")
                tables.append(table.assign(model=model_name, horizon=horizon,
                                           available=available, grouped_by=grouped_by))

    report = pd.concat(tables)[["model", "horizon", "available", "grouped_by", "band", "rows",
                                "model_mae", "persistence_mae", "improvement_pct",
                                "model_bias", "persistence_bias"]]
    report.to_csv(OUTPUT_PATH, index=False)
    print(f"\nSaved {OUTPUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
