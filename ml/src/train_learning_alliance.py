import sys
import pandas as pd
import numpy as np
import joblib
import os

from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    r2_score,
)

horizon = int(sys.argv[1]) if len(sys.argv) > 1 else 24

if horizon not in (24, 48, 72):
    raise ValueError("Horizon must be 24, 48, or 72.")

TRAIN_PATH = f"ml/data/processed/learning_alliance_model_train_{horizon}h.csv"
VALIDATION_PATH = f"ml/data/processed/learning_alliance_model_validation_{horizon}h.csv"
TARGET = f"pm25_future_{horizon}h"
MODEL_PATH = f"ml/models/learning_alliance_gradient_boosting_{horizon}h.pkl"

train = pd.read_csv(TRAIN_PATH)
validation = pd.read_csv(VALIDATION_PATH)

X_train = train.drop(columns=[TARGET])
y_train = train[TARGET]

X_validation = validation.drop(columns=[TARGET])
y_validation = validation[TARGET]

model = HistGradientBoostingRegressor(
    max_iter=200,
    max_leaf_nodes=15,
    learning_rate=0.05,
    min_samples_leaf=20,
    l2_regularization=1.0,
    random_state=42,
)

print(f"Training {horizon}-hour Learning Alliance Gradient Boosting model...")

model.fit(X_train, y_train)

predictions = model.predict(X_validation)
baseline_predictions = X_validation["pm25"]

mae = mean_absolute_error(y_validation, predictions)
rmse = np.sqrt(mean_squared_error(y_validation, predictions))
r2 = r2_score(y_validation, predictions)

baseline_mae = mean_absolute_error(y_validation, baseline_predictions)
improvement = (baseline_mae - mae) / baseline_mae * 100

print(f"\n========== {horizon}-HOUR VALIDATION RESULTS ==========")
print(f"Training rows:   {len(X_train)}")
print(f"Validation rows: {len(X_validation)}")
print(f"MAE:  {mae:.2f}")
print(f"RMSE: {rmse:.2f}")
print(f"R²:   {r2:.4f}")
print(f"\nPersistence baseline MAE: {baseline_mae:.2f}")
print(f"Improvement over baseline: {improvement:.2f}%")

os.makedirs("ml/models", exist_ok=True)
joblib.dump(model, MODEL_PATH)

print(f"\nModel saved: {MODEL_PATH}")
