"""Tests for the reusable station pipeline (splits and model selection)."""

import numpy as np
import pandas as pd
import pytest

from station_pipeline import GAP_HOURS, MIN_FOLDS_BEATING, paths, select_configs, split_masks


def hourly_frame(hours=2000):
    times = pd.date_range("2025-06-01", periods=hours, freq="h", tz="UTC")
    return pd.DataFrame({"timestamp": times, "pm25": np.arange(hours, dtype=float)})


def test_splits_are_chronological_disjoint_and_gapped():
    masks = split_masks(hourly_frame())
    t = hourly_frame()["timestamp"]
    train, val, test = (t[masks[k]] for k in ["train", "validation", "test"])

    assert not (masks["train"] & masks["validation"]).any()
    assert not (masks["validation"] & masks["test"]).any()
    assert train.max() < val.min() < val.max() < test.min()
    # at least 2 x GAP_HOURS between splits, so 72h targets never cross
    assert (val.min() - train.max()) >= pd.Timedelta(hours=2 * GAP_HOURS)
    assert (test.min() - val.max()) >= pd.Timedelta(hours=2 * GAP_HOURS)


def pooled_row(horizon, model, impr, smog, folds_beat, target_mode="change", feature_set="extended"):
    return dict(horizon=horizon, model=model, target_mode=target_mode, feature_set=feature_set,
                **{"pooled_impr_%": impr, "smog_pooled_impr_%": smog, "calm_pooled_impr_%": impr},
                folds_beat=folds_beat, folds=10)


def test_selection_rule_picks_best_eligible_config():
    pooled = pd.DataFrame([
        pooled_row(24, "a", impr=9.0, smog=-1.0, folds_beat=9),   # negative smog season: not eligible
        pooled_row(24, "b", impr=6.0, smog=2.0, folds_beat=MIN_FOLDS_BEATING - 1),  # too few folds
        pooled_row(24, "c", impr=4.0, smog=1.0, folds_beat=MIN_FOLDS_BEATING),      # eligible
        pooled_row(24, "rolling_24h_mean", impr=5.0, smog=3.0, folds_beat=10, target_mode="-"),  # baseline
        pooled_row(48, "d", impr=3.0, smog=-0.5, folds_beat=9),
        pooled_row(72, "e", impr=2.0, smog=1.0, folds_beat=9),
    ]).sort_values(["horizon", "pooled_impr_%"], ascending=[True, False])

    chosen = select_configs(pooled)

    assert chosen[24]["model"] == "c"
    assert chosen[48] is None  # no eligible config -> horizon unavailable
    assert chosen[72]["model"] == "e"


def test_model_town_results_were_saved_if_pipeline_ran():
    p = paths("model_town")
    if not p["metadata"].exists():
        pytest.skip("Model Town pipeline not run")
    import json
    meta = json.loads(p["metadata"].read_text())
    assert meta["station"]["sensor_id"] == 13192746
    for info in meta["horizons"].values():
        if info.get("available"):
            assert info["test"]["improvement_over_persistence_pct"] > 0
