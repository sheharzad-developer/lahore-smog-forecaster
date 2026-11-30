"""Forecast pipeline for one additional station, using the same protocol as
the Learning Alliance (DHA) v2 models.

Reuses the tested feature code (la_features.py) and the candidate models,
baselines and scoring from la_experiments.py, so results are directly
comparable with DHA. The DHA pipeline itself is not modified.

Stages (run in order, from the project root):

    python ml/src/station_pipeline.py model_town export       # DB -> CSV
    python ml/src/station_pipeline.py model_town experiments  # pre-test data only
    python ml/src/station_pipeline.py model_town train        # rule-based selection
    python ml/src/station_pipeline.py model_town evaluate     # ONE-TIME test check

The model choice is made automatically by a rule fixed in advance (see
select_configs), never by looking at test results.
"""

import json
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from la_experiments import FOLD_MONTHS, HIGH_PM25, TARGET_MODES, model_factories, score
from error_bands import concentration_band_errors, print_band_errors
from la_features import BASE_FEATURES, EXTENDED_FEATURES, HORIZONS, build_features

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

STATIONS = {
    "model_town": {
        "name": "Model Town",
        "station_id": 4,
        "sensor_id": 13192746,
    },
}

FEATURE_SETS = {"base": BASE_FEATURES, "extended": EXTENDED_FEATURES}
GAP_HOURS = 72  # left out on each side of every split boundary
SMOG_MONTHS = ["2025-11", "2025-12", "2026-01", "2026-02", "2026-03"]
MIN_FOLDS_BEATING = 8
MIN_TEST_MONTHS_BEATING = 2


def paths(key):
    return {
        "raw": PROJECT_ROOT / f"ml/data/raw/{key}_{STATIONS[key]['sensor_id']}_pm25.csv",
        "folds": PROJECT_ROOT / f"ml/reports/{key}_walk_forward_folds.csv",
        "pooled": PROJECT_ROOT / f"ml/reports/{key}_walk_forward_pooled.csv",
        "test": PROJECT_ROOT / f"ml/reports/{key}_test_results.csv",
        "bands": PROJECT_ROOT / f"ml/reports/{key}_test_error_bands.csv",
        "metadata": PROJECT_ROOT / f"ml/models/{key}_v2_metadata.json",
        "model": lambda h: PROJECT_ROOT / f"ml/models/{key}_v2_{h}h.pkl",
    }


# ---------- export ----------

def export(key):
    """Copy this station's stored readings from PostgreSQL to a CSV."""
    from database import get_db_connection

    station = STATIONS[key]
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT measured_at, pm25 FROM pm25_readings "
            "WHERE station_id = %s AND sensor_id = %s ORDER BY measured_at",
            (station["station_id"], station["sensor_id"]),
        ).fetchall()

    df = pd.DataFrame(rows, columns=["timestamp", "pm25"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df["sensor_id"] = station["sensor_id"]
    path = paths(key)["raw"]
    df.to_csv(path, index=False)
    print(f"Exported {len(df)} readings ({df.timestamp.min()} to {df.timestamp.max()}) -> {path}")


# ---------- splits ----------

def load_features(key):
    return build_features(pd.read_csv(paths(key)["raw"]))


def split_masks(features):
    """Chronological 70 / 15 / 15 split by time, with GAP_HOURS left out on
    each side of each boundary (same rule as split_learning_alliance.py)."""
    t = features["timestamp"]
    start, end = t.min(), t.max()
    gap = pd.Timedelta(hours=GAP_HOURS)
    train_end = start + (end - start) * 0.70
    validation_end = start + (end - start) * 0.85

    return {
        "train": t <= train_end - gap,
        "validation": (t >= train_end + gap) & (t <= validation_end - gap),
        "test": t >= validation_end + gap,
    }


# ---------- experiments (pre-test data only) ----------

def experiments(key):
    features = load_features(key)
    masks = split_masks(features)
    rows = features[masks["train"] | masks["validation"]].reset_index(drop=True)
    test_start = features.loc[masks["test"], "timestamp"].min()
    assert rows["timestamp"].max() < test_start, "test rows leaked into experiments"

    for name, mask in masks.items():
        part = features[mask]
        print(f"{name:<10} {len(part):>5} rows  {part.timestamp.min():%Y-%m-%d} to {part.timestamp.max():%Y-%m-%d}")

    factories = model_factories()
    records = []
    started = time.time()

    for horizon in HORIZONS:
        target = f"pm25_future_{horizon}h"
        for fold_start in FOLD_MONTHS:
            fold_end = fold_start + pd.offsets.MonthBegin(1)
            train_mask = rows["timestamp"] + pd.Timedelta(hours=horizon) < fold_start
            test_mask = (rows["timestamp"] >= fold_start) & (rows["timestamp"] < fold_end)

            for set_name, cols in FEATURE_SETS.items():
                train = rows[train_mask].dropna(subset=cols + [target])
                test = rows[test_mask].dropna(subset=cols + [target])
                if len(train) < 1000 or len(test) < 100:
                    continue

                actual = test[target].to_numpy()
                preds = {("persistence", "-"): test["pm25"].to_numpy(),
                         ("rolling_24h_mean", "-"): test["pm25_rolling_24h"].to_numpy()}
                for model_name, make in factories.items():
                    for mode in TARGET_MODES:
                        y = train[target] - train["pm25"] if mode == "change" else train[target]
                        p = make().fit(train[cols], y).predict(test[cols])
                        if mode == "change":
                            p = p + test["pm25"].to_numpy()
                        preds[(model_name, mode)] = np.clip(p, 0, None)

                for (model_name, mode), p in preds.items():
                    mae, rmse, r2 = score(actual, p)
                    records.append(dict(horizon=horizon, fold=fold_start.strftime("%Y-%m"),
                                        feature_set=set_name, model=model_name, target_mode=mode,
                                        n_test=len(test), mae=mae, rmse=rmse, r2=r2))
        print(f"  {horizon}h done ({time.time() - started:.0f}s)")

    results = pd.DataFrame(records)
    results.to_csv(paths(key)["folds"], index=False)
    pooled = pool(results)
    pooled.to_csv(paths(key)["pooled"], index=False)

    for horizon in HORIZONS:
        print(f"\n===== {horizon}h walk-forward (pooled over all fold rows; persistence = 0%) =====")
        view = pooled[pooled["horizon"] == horizon].drop(columns="horizon").head(8)
        print(view.round(2).to_string(index=False))


def pool(results):
    """Pooled MAE improvement over persistence on identical rows."""
    results = results.copy()
    results["abs_err_total"] = results["mae"] * results["n_test"]
    keys = ["horizon", "fold", "feature_set"]
    persistence = results[results["model"] == "persistence"].set_index(keys)["abs_err_total"]
    results = results.join(persistence.rename("p_total"), on=keys)
    results["smog"] = results["fold"].isin(SMOG_MONTHS)

    def impr(d):
        return (1 - d["abs_err_total"].sum() / d["p_total"].sum()) * 100

    rows = []
    for k, d in results[results["model"] != "persistence"].groupby(
            ["horizon", "model", "target_mode", "feature_set"]):
        rows.append({
            "horizon": k[0], "model": k[1], "target_mode": k[2], "feature_set": k[3],
            "pooled_impr_%": impr(d),
            "smog_pooled_impr_%": impr(d[d["smog"]]),
            "calm_pooled_impr_%": impr(d[~d["smog"]]),
            "folds_beat": int((d["abs_err_total"] < d["p_total"]).sum()),
            "folds": len(d),
        })
    return pd.DataFrame(rows).sort_values(["horizon", "pooled_impr_%"], ascending=[True, False])


def select_configs(pooled):
    """Rule fixed before any test evaluation: best pooled improvement among
    model configs beating persistence in >= MIN_FOLDS_BEATING folds with a
    positive smog-season result. No eligible config -> horizon unavailable."""
    chosen = {}
    for horizon in HORIZONS:
        candidates = pooled[
            (pooled["horizon"] == horizon)
            & (pooled["model"] != "rolling_24h_mean")
            & (pooled["folds_beat"] >= MIN_FOLDS_BEATING)
            & (pooled["smog_pooled_impr_%"] > 0)
        ]
        chosen[horizon] = None if candidates.empty else candidates.iloc[0].to_dict()
    return chosen


# ---------- train ----------

def train(key):
    features = load_features(key)
    masks = split_masks(features)
    rows = features[masks["train"] | masks["validation"]]
    chosen = select_configs(pd.read_csv(paths(key)["pooled"]))
    factories = model_factories()

    metadata = {"version": "v2", "station": {**STATIONS[key], "key": key}, "horizons": {}}
    for horizon, choice in chosen.items():
        if choice is None:
            print(f"{horizon}h: no configuration met the selection rule -> unavailable")
            metadata["horizons"][str(horizon)] = {"available": False, "reason": "No configuration met the walk-forward selection rule."}
            continue

        cols = FEATURE_SETS[choice["feature_set"]]
        target = f"pm25_future_{horizon}h"
        data = rows.dropna(subset=cols + [target])
        y = data[target] - data["pm25"] if choice["target_mode"] == "change" else data[target]
        model = factories[choice["model"]]().fit(data[cols], y)
        joblib.dump(model, paths(key)["model"](horizon))

        metadata["horizons"][str(horizon)] = {
            "model_file": paths(key)["model"](horizon).name,
            "model": choice["model"], "target_mode": choice["target_mode"],
            "feature_set": choice["feature_set"], "features": cols,
            "training_rows": int(len(data)),
            "training_range": [str(data.timestamp.min()), str(data.timestamp.max())],
            "walk_forward": {
                "pooled_improvement_pct": round(choice["pooled_impr_%"], 2),
                "smog_season_improvement_pct": round(choice["smog_pooled_impr_%"], 2),
                "folds_beating_persistence": f"{int(choice['folds_beat'])}/{int(choice['folds'])}",
            },
            "available": False,  # set by the one-time test evaluation
        }
        print(f"{horizon}h: {choice['model']} / {choice['target_mode']} / {choice['feature_set']} "
              f"(walk-forward {choice['pooled_impr_%']:+.2f}%, smog {choice['smog_pooled_impr_%']:+.2f}%, "
              f"{int(choice['folds_beat'])}/{int(choice['folds'])} folds) trained on {len(data)} rows")

    paths(key)["metadata"].write_text(json.dumps(metadata, indent=2))


# ---------- one-time test evaluation ----------

def evaluate(key):
    features = load_features(key)
    test = features[split_masks(features)["test"]]
    meta_path = paths(key)["metadata"]
    metadata = json.loads(meta_path.read_text())
    rows = []
    band_tables = []

    for horizon in HORIZONS:
        info = metadata["horizons"][str(horizon)]
        if "model_file" not in info:
            print(f"\n{horizon}h: unavailable (no model selected)")
            continue

        target = f"pm25_future_{horizon}h"
        cols = info["features"]
        data = test.dropna(subset=cols + [target])
        actual = data[target].to_numpy()

        model = joblib.load(meta_path.parent / info["model_file"])
        pred = model.predict(data[cols])
        if info["target_mode"] == "change":
            pred = pred + data["pm25"].to_numpy()
        pred = np.clip(pred, 0, None)
        persistence = data["pm25"].to_numpy()

        mae, rmse, r2 = score(actual, pred)
        p_mae, p_rmse, p_r2 = score(actual, persistence)
        high = actual >= HIGH_PM25
        months = data["timestamp"].dt.strftime("%Y-%m").to_numpy()
        monthly = []
        for month in sorted(set(months)):
            m = months == month
            monthly.append((month, int(m.sum()), score(actual[m], pred[m])[0], score(actual[m], persistence[m])[0]))

        improvement = (1 - mae / p_mae) * 100
        months_beating = sum(model_mae < p for _, _, model_mae, p in monthly)
        available = improvement > 0 and months_beating >= MIN_TEST_MONTHS_BEATING

        print(f"\n===== {horizon}h TEST ({len(data)} rows, {data.timestamp.min():%Y-%m-%d} to {data.timestamp.max():%Y-%m-%d}) =====")
        print(f"model        MAE {mae:6.2f}  RMSE {rmse:6.2f}  R² {r2:.3f}  high-PM2.5 MAE {np.mean(np.abs(actual[high] - pred[high])):.1f}")
        print(f"persistence  MAE {p_mae:6.2f}  RMSE {p_rmse:6.2f}  R² {p_r2:.3f}  high-PM2.5 MAE {np.mean(np.abs(actual[high] - persistence[high])):.1f}")
        for month, n, model_mae, p in monthly:
            print(f"  {month}: model {model_mae:6.2f} vs persistence {p:6.2f} ({n} rows) {'beats' if model_mae < p else 'loses'}")
        print(f"improvement {improvement:+.2f}% | months beating persistence {months_beating}/{len(monthly)} | AVAILABLE: {available}")
        bands = concentration_band_errors(actual, pred, persistence)
        print_band_errors(bands, f"{horizon}h error by actual PM2.5 concentration:")
        band_tables.append(bands.assign(horizon=horizon))

        info["test"] = {"rows": len(data), "mae": round(mae, 2), "rmse": round(rmse, 2), "r2": round(r2, 4),
                        "persistence_mae": round(p_mae, 2), "improvement_over_persistence_pct": round(improvement, 2),
                        "months_beating_persistence": f"{months_beating}/{len(monthly)}"}
        info["available"] = bool(available)
        rows.append({"horizon": horizon, **info["test"], "available": available})

    pd.DataFrame(rows).to_csv(paths(key)["test"], index=False)
    if band_tables:
        pd.concat(band_tables).to_csv(paths(key)["bands"], index=False)
    meta_path.write_text(json.dumps(metadata, indent=2))
    print(f"\nSaved {paths(key)['test'].name} and updated {meta_path.name}")


if __name__ == "__main__":
    key, stage = sys.argv[1], sys.argv[2]
    {"export": export, "experiments": experiments, "train": train, "evaluate": evaluate}[stage](key)
