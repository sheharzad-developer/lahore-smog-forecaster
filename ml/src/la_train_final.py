"""Train the selected Learning Alliance models (v2) on all pre-test data.

Model choices come from walk-forward experiments on pre-test data only
(see ml/src/la_experiments.py and ml/reports/la_walk_forward_pooled.csv).
The held-out test split is NOT used here.

Writes new files; the original learning_alliance_gradient_boosting_*.pkl
models are left untouched.

Run from the project root:

    python ml/src/la_train_final.py
"""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor

from la_experiments import load_pretest_rows
from la_features import EXTENDED_FEATURES

MODEL_DIR = Path("ml/models")
METADATA_PATH = MODEL_DIR / "learning_alliance_v2_metadata.json"
SENSOR = {
    "name": "Learning Alliance Intl. DHA",
    "sensor_id": 13154528,
    "location_id": 4527173,
}

# Chosen by pooled walk-forward MAE improvement over persistence, requiring
# >= 8 of 10 folds beating persistence and a positive smog-season result.
SELECTED = {
    24: {
        "model": "random_forest",
        "target_mode": "change",
        "make": lambda: RandomForestRegressor(
            n_estimators=200, min_samples_leaf=20, max_features=0.5,
            n_jobs=-1, random_state=42,
        ),
    },
    48: {
        "model": "hgb_original",
        "target_mode": "change",
        "make": lambda: HistGradientBoostingRegressor(
            max_iter=200, max_leaf_nodes=15, learning_rate=0.05,
            min_samples_leaf=20, l2_regularization=1.0, random_state=42,
        ),
    },
    72: {
        "model": "hgb_regularized",
        "target_mode": "level",
        "make": lambda: HistGradientBoostingRegressor(
            max_iter=150, max_leaf_nodes=7, learning_rate=0.05,
            min_samples_leaf=100, l2_regularization=10.0, random_state=42,
        ),
    },
}


def model_path(horizon):
    return MODEL_DIR / f"learning_alliance_v2_{horizon}h.pkl"


def train():
    rows = load_pretest_rows()
    pooled = pd.read_csv("ml/reports/la_walk_forward_pooled.csv")
    metadata = {
        "version": "v2",
        "sensor": SENSOR,
        "features": EXTENDED_FEATURES,
        "horizons": {},
    }

    for horizon, choice in SELECTED.items():
        target = f"pm25_future_{horizon}h"
        data = rows.dropna(subset=EXTENDED_FEATURES + [target])

        y = data[target] - data["pm25"] if choice["target_mode"] == "change" else data[target]
        model = choice["make"]().fit(data[EXTENDED_FEATURES], y)

        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        joblib.dump(model, model_path(horizon))

        wf = pooled[
            (pooled["horizon"] == horizon)
            & (pooled["model"] == choice["model"])
            & (pooled["target_mode"] == choice["target_mode"])
            & (pooled["feature_set"] == "extended")
        ].iloc[0]

        metadata["horizons"][str(horizon)] = {
            "model_file": model_path(horizon).name,
            "model": choice["model"],
            "target_mode": choice["target_mode"],
            "training_rows": int(len(data)),
            "training_range": [str(data["timestamp"].min()), str(data["timestamp"].max())],
            "walk_forward": {
                "pooled_improvement_pct": round(float(wf["pooled_impr_%"]), 2),
                "smog_season_improvement_pct": round(float(wf["smog_pooled_impr_%"]), 2),
                "folds_beating_persistence": f"{int(wf['folds_beat'])}/10",
            },
            # Set by la_evaluate_test.py after the one-time test evaluation
            "available": False,
        }

        print(f"{horizon}h: {choice['model']} ({choice['target_mode']}) "
              f"trained on {len(data)} rows -> {model_path(horizon)}")

    METADATA_PATH.write_text(json.dumps(metadata, indent=2))
    print(f"Metadata: {METADATA_PATH}")


def predict(model, features: pd.DataFrame, target_mode: str) -> np.ndarray:
    """Turn raw model output into a PM2.5 forecast (never negative)."""
    raw = model.predict(features[EXTENDED_FEATURES])
    if target_mode == "change":
        raw = raw + features["pm25"].to_numpy()
    return np.clip(raw, 0, None)


if __name__ == "__main__":
    train()
