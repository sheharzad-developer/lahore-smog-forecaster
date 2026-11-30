"""One-time held-out test evaluation of the Learning Alliance v2 models.

Compares v2, the original v1 models and persistence on exactly the same
test rows, then applies the deployment gate fixed before evaluation:

    A horizon is available only if the v2 model beats persistence on test
    MAE overall AND in at least 2 of the 3 test months.

Do not tune models after reading these results.

Run from the project root:

    python ml/src/la_evaluate_test.py
"""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from error_bands import concentration_band_errors, print_band_errors
from la_features import BASE_FEATURES, EXTENDED_FEATURES, HORIZONS, build_features
from la_train_final import METADATA_PATH, MODEL_DIR, predict

RAW_PATH = "ml/data/raw/learning_alliance_pm25.csv"
TEST_SPLIT_PATH = "ml/data/processed/learning_alliance_test.csv"
REPORT_PATH = Path("ml/reports/la_test_results.csv")
BANDS_REPORT_PATH = Path("ml/reports/la_test_error_bands.csv")
HIGH_PM25 = 150
MIN_MONTHS_BEATING = 2


def metrics(actual, predicted):
    error = actual - predicted
    ss_tot = np.sum((actual - actual.mean()) ** 2)
    return {
        "mae": float(np.mean(np.abs(error))),
        "rmse": float(np.sqrt(np.mean(error ** 2))),
        "r2": float(1 - np.sum(error ** 2) / ss_tot),
        "p90_abs_error": float(np.percentile(np.abs(error), 90)),
    }


def evaluate():
    metadata = json.loads(METADATA_PATH.read_text())
    features = build_features(pd.read_csv(RAW_PATH))

    test_times = set(pd.to_datetime(pd.read_csv(TEST_SPLIT_PATH)["timestamp"], utc=True))
    test = features[features["timestamp"].isin(test_times)]

    rows = []
    band_tables = []
    for horizon in HORIZONS:
        target = f"pm25_future_{horizon}h"
        info = metadata["horizons"][str(horizon)]

        # Same rows for every method: those where v2 and v1 inputs exist
        data = test.dropna(subset=EXTENDED_FEATURES + BASE_FEATURES + [target]).copy()
        actual = data[target].to_numpy()

        v2 = joblib.load(MODEL_DIR / info["model_file"])
        v1 = joblib.load(MODEL_DIR / f"learning_alliance_gradient_boosting_{horizon}h.pkl")

        predictions = {
            "v2": predict(v2, data, info["target_mode"]),
            "v1_original": v1.predict(data[BASE_FEATURES]),
            "persistence": data["pm25"].to_numpy(),
        }

        months = data["timestamp"].dt.strftime("%Y-%m")
        high = actual >= HIGH_PM25

        print(f"\n========== {horizon}h TEST ({len(data)} rows, "
              f"{data['timestamp'].min():%Y-%m-%d} to {data['timestamp'].max():%Y-%m-%d}) ==========")

        for name, pred in predictions.items():
            overall = metrics(actual, pred)
            high_mae = float(np.mean(np.abs(actual[high] - pred[high])))
            rows.append({"horizon": horizon, "method": name, "period": "all",
                         "rows": len(data), **overall, "high_pm25_mae": high_mae})

            for month in sorted(months.unique()):
                mask = (months == month).to_numpy()
                rows.append({"horizon": horizon, "method": name, "period": month,
                             "rows": int(mask.sum()), **metrics(actual[mask], pred[mask])})

        table = pd.DataFrame([r for r in rows if r["horizon"] == horizon])
        overall_table = table[table["period"] == "all"].set_index("method")
        print(overall_table[["mae", "rmse", "r2", "p90_abs_error", "high_pm25_mae"]].round(2).to_string())

        monthly = table[table["period"] != "all"].pivot(index="period", columns="method", values="mae")
        monthly["v2_beats_persistence"] = monthly["v2"] < monthly["persistence"]
        print("\nMAE by month:")
        print(monthly.round(2).to_string())

        improvement = (1 - overall_table.loc["v2", "mae"] / overall_table.loc["persistence", "mae"]) * 100
        months_beating = int(monthly["v2_beats_persistence"].sum())
        available = improvement > 0 and months_beating >= MIN_MONTHS_BEATING

        print(f"\nv2 improvement over persistence: {improvement:+.2f}% | "
              f"months beating persistence: {months_beating}/{len(monthly)} | "
              f"AVAILABLE: {available}")
        bands = concentration_band_errors(actual, predictions["v2"], predictions["persistence"])
        print_band_errors(bands, f"v2 {horizon}h error by actual PM2.5 concentration:")
        band_tables.append(bands.assign(horizon=horizon))

        info["test"] = {
            "rows": len(data),
            "range": [str(data["timestamp"].min()), str(data["timestamp"].max())],
            "mae": round(overall_table.loc["v2", "mae"], 2),
            "rmse": round(overall_table.loc["v2", "rmse"], 2),
            "r2": round(overall_table.loc["v2", "r2"], 4),
            "persistence_mae": round(overall_table.loc["persistence", "mae"], 2),
            "improvement_over_persistence_pct": round(improvement, 2),
            "months_beating_persistence": f"{months_beating}/{len(monthly)}",
        }
        info["available"] = bool(available)

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(REPORT_PATH, index=False)
    pd.concat(band_tables).to_csv(BANDS_REPORT_PATH, index=False)
    METADATA_PATH.write_text(json.dumps(metadata, indent=2))
    print(f"\nSaved {REPORT_PATH} and updated {METADATA_PATH}")


if __name__ == "__main__":
    evaluate()
