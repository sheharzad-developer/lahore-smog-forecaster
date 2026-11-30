"""Feature importance for the Learning Alliance gradient boosting models.

HistGradientBoostingRegressor has no `feature_importances_` attribute,
so this uses permutation importance: shuffle one feature at a time and
measure how much the mean absolute error increases.

Run from the project root (horizon defaults to 24):

    python ml/src/feature_importance.py
    python ml/src/feature_importance.py 48
"""

import sys

import joblib
import pandas as pd
from sklearn.inspection import permutation_importance

horizon = int(sys.argv[1]) if len(sys.argv) > 1 else 24

if horizon not in [24, 48, 72]:
    raise ValueError("Horizon must be 24, 48, or 72.")

TARGET = f"pm25_future_{horizon}h"
MODEL_PATH = f"ml/models/learning_alliance_gradient_boosting_{horizon}h.pkl"
DATA_PATH = "ml/data/processed/learning_alliance_model_{split}_" + f"{horizon}h.csv"

model = joblib.load(MODEL_PATH)
results = {}

for split in ["train", "validation"]:
    df = pd.read_csv(DATA_PATH.format(split=split))

    X = df.drop(columns=[TARGET])
    y = df[TARGET]

    if list(X.columns) != list(model.feature_names_in_):
        raise ValueError(
            f"{split} columns don't match the features the model was trained on."
        )

    result = permutation_importance(
        model,
        X,
        y,
        scoring="neg_mean_absolute_error",
        n_repeats=10,
        random_state=42,
        n_jobs=-1,
    )

    results[f"{split}_mae_increase"] = result.importances_mean

importance = pd.DataFrame(results, index=model.feature_names_in_)
importance = importance.sort_values("train_mae_increase", ascending=False)

print(f"========== {horizon}-HOUR FEATURE IMPORTANCE ==========")
print("MAE increase (µg/m³) when each feature is shuffled.")
print("Negative = the model does slightly better without that feature.\n")
print(importance.round(3).to_string())
