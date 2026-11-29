"""Walk-forward model experiments for Learning Alliance (no test data).

Each fold scores one calendar month using a model trained only on rows
whose targets fall before that month starts. Only rows from the existing
train and validation splits are used, so the held-out test period
(learning_alliance_test.csv) never influences model selection.

Run from the project root:

    python ml/src/la_experiments.py
"""

import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import (
    ExtraTreesRegressor,
    HistGradientBoostingRegressor,
    RandomForestRegressor,
)
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from la_features import BASE_FEATURES, EXTENDED_FEATURES, HORIZONS, build_features

RAW_PATH = "ml/data/raw/learning_alliance_pm25.csv"
SPLIT_PATH = "ml/data/processed/learning_alliance_{}.csv"
REPORT_DIR = Path("ml/reports")

FOLD_MONTHS = pd.date_range("2025-11-01", "2026-08-01", freq="MS", tz="UTC")
HIGH_PM25 = 150  # µg/m³: "very unhealthy" episodes for error analysis


def model_factories():
    """Candidate models. Each entry returns a fresh, unfitted model."""
    return {
        "hgb_original": lambda: HistGradientBoostingRegressor(
            max_iter=200, max_leaf_nodes=15, learning_rate=0.05,
            min_samples_leaf=20, l2_regularization=1.0, random_state=42,
        ),
        "hgb_regularized": lambda: HistGradientBoostingRegressor(
            max_iter=150, max_leaf_nodes=7, learning_rate=0.05,
            min_samples_leaf=100, l2_regularization=10.0, random_state=42,
        ),
        "random_forest": lambda: RandomForestRegressor(
            n_estimators=200, min_samples_leaf=20, max_features=0.5,
            n_jobs=-1, random_state=42,
        ),
        "extra_trees": lambda: ExtraTreesRegressor(
            n_estimators=200, min_samples_leaf=20, max_features=0.7,
            n_jobs=-1, random_state=42,
        ),
        "ridge": lambda: make_pipeline(StandardScaler(), Ridge(alpha=10.0)),
    }


FEATURE_SETS = {"base": BASE_FEATURES, "extended": EXTENDED_FEATURES}

# "level" predicts PM2.5 directly; "change" predicts PM2.5(t+h) - PM2.5(t)
# and adds the current reading back, which lets tree models follow
# pollution levels they never saw during training.
TARGET_MODES = ["level", "change"]


def load_pretest_rows():
    """Features for exactly the rows in the train and validation splits."""
    features = build_features(pd.read_csv(RAW_PATH))

    keep = set()
    for split in ["train", "validation"]:
        split_df = pd.read_csv(SPLIT_PATH.format(split))
        keep |= set(pd.to_datetime(split_df["timestamp"], utc=True))

    test_start = pd.to_datetime(
        pd.read_csv(SPLIT_PATH.format("test"))["timestamp"], utc=True
    ).min()

    rows = features[features["timestamp"].isin(keep)].copy()
    assert rows["timestamp"].max() < test_start, "test rows leaked into experiments"
    return rows.reset_index(drop=True)


def score(actual, predicted):
    error = actual - predicted
    mae = float(np.mean(np.abs(error)))
    rmse = float(np.sqrt(np.mean(error ** 2)))
    ss_tot = float(np.sum((actual - actual.mean()) ** 2))
    r2 = 1 - float(np.sum(error ** 2)) / ss_tot if ss_tot else np.nan
    return mae, rmse, r2


def run():
    rows = load_pretest_rows()
    factories = model_factories()
    records = []
    started = time.time()

    for horizon in HORIZONS:
        target = f"pm25_future_{horizon}h"

        for fold_start in FOLD_MONTHS:
            fold_end = fold_start + pd.offsets.MonthBegin(1)
            target_time = rows["timestamp"] + pd.Timedelta(hours=horizon)

            # Train only on rows whose target is known before the fold starts
            train_mask = target_time < fold_start
            test_mask = (rows["timestamp"] >= fold_start) & (rows["timestamp"] < fold_end)

            for set_name, features in FEATURE_SETS.items():
                needed = features + [target]
                train = rows[train_mask].dropna(subset=needed)
                test = rows[test_mask].dropna(subset=needed)

                if len(train) < 1000 or len(test) < 100:
                    continue

                actual = test[target].to_numpy()
                base = dict(horizon=horizon, fold=fold_start.strftime("%Y-%m"),
                            feature_set=set_name, n_train=len(train), n_test=len(test))

                predictions = {
                    ("persistence", "-"): test["pm25"].to_numpy(),
                    ("rolling_24h_mean", "-"): test["pm25_rolling_24h"].to_numpy(),
                }

                for model_name, make_model in factories.items():
                    for mode in TARGET_MODES:
                        y = train[target] - train["pm25"] if mode == "change" else train[target]
                        model = make_model().fit(train[features], y)
                        pred = model.predict(test[features])
                        if mode == "change":
                            pred = pred + test["pm25"].to_numpy()
                        predictions[(model_name, mode)] = np.clip(pred, 0, None)

                high = actual >= HIGH_PM25
                for (model_name, mode), pred in predictions.items():
                    mae, rmse, r2 = score(actual, pred)
                    high_mae = float(np.mean(np.abs(actual[high] - pred[high]))) if high.any() else np.nan
                    records.append({**base, "model": model_name, "target_mode": mode,
                                    "mae": mae, "rmse": rmse, "r2": r2,
                                    "n_high": int(high.sum()), "high_mae": high_mae})

            print(f"  {horizon}h fold {fold_start:%Y-%m} done ({time.time() - started:.0f}s)")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    results = pd.DataFrame(records)
    results.to_csv(REPORT_DIR / "la_walk_forward_folds.csv", index=False)
    summarize(results)


def summarize(results):
    # Compare every model with persistence on exactly the same rows:
    # the extended feature set drops extra rows, so match on feature_set too
    keys = ["horizon", "fold", "feature_set"]
    persistence = (
        results[results["model"] == "persistence"]
        .set_index(keys)[["mae", "high_mae"]]
        .rename(columns={"mae": "persistence_mae", "high_mae": "persistence_high_mae"})
    )

    merged = results.join(persistence, on=keys)
    merged["beats_persistence"] = merged["mae"] < merged["persistence_mae"]
    merged["improvement_pct"] = (1 - merged["mae"] / merged["persistence_mae"]) * 100

    summary = (
        merged.groupby(["horizon", "model", "target_mode", "feature_set"])
        .agg(
            folds=("fold", "count"),
            mean_mae=("mae", "mean"),
            mean_rmse=("rmse", "mean"),
            mean_r2=("r2", "mean"),
            mean_improvement_pct=("improvement_pct", "mean"),
            worst_fold_improvement_pct=("improvement_pct", "min"),
            folds_beating_persistence=("beats_persistence", "sum"),
            high_mae=("high_mae", "mean"),
        )
        .reset_index()
        .sort_values(["horizon", "mean_improvement_pct"], ascending=[True, False])
    )

    summary.to_csv(REPORT_DIR / "la_walk_forward_summary.csv", index=False)

    pd.set_option("display.width", 200)
    for horizon in HORIZONS:
        print(f"\n========== {horizon}h WALK-FORWARD (10 monthly folds, pre-test data only) ==========")
        view = summary[summary["horizon"] == horizon].drop(columns=["horizon"])
        print(view.round(2).head(12).to_string(index=False))


if __name__ == "__main__":
    run()
