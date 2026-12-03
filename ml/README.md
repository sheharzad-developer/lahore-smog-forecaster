# Lahore Smog Forecaster — ML Pipeline

Experimental hourly PM2.5 forecasts for one OpenAQ sensor in Lahore.
These are **not** citywide measurements or health advisories, and the
models are only modestly better than a naive baseline (details below).

All commands run from the **project root** with the backend virtualenv
active (`source backend/.venv/bin/activate`).

## 1. Architecture

```
OpenAQ API ──hourly collector (backend/collect_readings.py)──► PostgreSQL pm25_readings
                                          │  last 240 hours of sensor 13154528
                                          ▼
                    backend/services/la_forecast_service.py  (load_readings)
                    (features: ml/src/la_features.py, models: ml/models/learning_alliance_v2_*)
                                          │
                                          ▼
     FastAPI /api/forecast, /api/sensor-summary, /api/readings/daily ──► React dashboard (Overview page)
```

Until December 2026 these endpoints read `ml/data/raw/learning_alliance_pm25_latest.csv`
(written by `ml/src/fetch_learning_alliance_latest.py`). They now read the same readings
from PostgreSQL; a comparison over the overlapping 240 hours found identical values,
features, model output and summaries. The CSV script still runs but the API no longer uses it.

- **Collection** (hourly) and **training** (manual) are separate. Models are never retrained automatically.
- `ml/src/la_features.py` is the single source of feature code for training *and* live inference.

## 2. Sensors

| Sensor | OpenAQ IDs | Status (Nov 27, 2026) | Role |
|---|---|---|---|
| Learning Alliance Intl., DHA | sensor 13154528, location 4527173 | Reporting hourly | **Live forecasts (v2)** |
| Gulberg III | sensor 13238783, location 4618814 | No data since 2026-11-26 10:00 UTC | Original pipeline, kept unchanged |

`ml/src/discover_lahore_sensors.py` lists all PM2.5 sensors around Lahore; `ml/src/audit_top_sensors.py` compares data quality.

## 3. Data quality (Learning Alliance, verified)

`ml/data/raw/learning_alliance_pm25.csv`, 2025-05-26 09:00 → 2026-11-27 14:00 UTC:

- 12,490 hourly readings; 716 missing hours; **94.58 %** coverage; longest unbroken run 1,597 h.
- No duplicates, null or negative values. 7 zero readings; 20 readings above 500 µg/m³ (kept: plausible episodes).
- Largest gaps: 116 h (Mar 2026), 107 h and 102 h (Jul 2025), 80 h (Feb 2026). Monthly coverage is ≥ 84 % except May 2025 (partial first month) and Jul 2025 (69 %).
- **Sensor behaviour:** 85–97 % of readings are whole numbers in smog season vs 10–18 % in summer, suggesting a different reporting mode at high concentrations. Low-cost optical sensors can also read high in humid/foggy air; this cannot be checked without humidity data.

## 4. Feature engineering

All features use **exact hourly timestamps** on a complete hourly grid, so a missing hour gives a missing feature rather than the wrong hour's value. Every feature at time *t* uses only readings at or before *t*.

| Feature | Definition |
|---|---|
| `pm25` | Reading at *t* |
| `pm25_lag_{1,3,6,24}` | Reading exactly N hours earlier |
| `pm25_rolling_{3,6,24}h` | Mean of hours *t−1 … t−N* (all must exist) |
| `pm25_rolling_{72,168}h` | Mean of the previous 72 h / week (≥ 75 % of hours must exist) — *v2* |
| `pm25_rolling_std_24h` | Std. dev. of the previous 24 h — *v2* |
| `pm25_change_{1,24}h` | `pm25 − pm25_lag_1`, `pm25 − pm25_lag_24` — *v2* |
| `hour_*`, `day_of_week_*`, `month_*` | Sine/cosine of Lahore local time |
| `pm25_future_{24,48,72}h` (targets) | Reading exactly N hours later |

v2 also lets a model predict the **change** `pm25(t+h) − pm25(t)` and add the current reading back, which helps tree models follow pollution levels outside their training range.

## 5. Train / validation / test strategy

Existing chronological split (`ml/src/split_learning_alliance.py`), unchanged:

| Split | Rows | Range (UTC) |
|---|---|---|
| Train | 8,471 | 2025-05-26 → 2026-06-12 |
| Validation | 1,825 | 2026-06-18 → 2026-09-03 |
| Test | 1,906 | 2026-09-09 → 2026-11-27 |

72 hours are left out on each side of every boundary. Verified: for every horizon, the last training target falls before the first validation row, and the last validation target before the first test row.

**Model selection (v2)** uses walk-forward folds over the train + validation rows only: each month from Nov 2025 to Aug 2026 is scored by a model trained on rows whose targets fall before that month. This covers smog season, which the summer-only validation split does not. The test split was not used for any choice.

> The test split had already been evaluated with the v1 models before v2 was built, so v2 test results are a second look at that period, not a pristine hold-out.

## 6. Model experiments (walk-forward, pre-test data only)

Candidates: persistence, trailing 24 h mean, two HistGradientBoosting settings, Random Forest, Extra Trees, Ridge — each with base/extended features and level/change targets. XGBoost/LightGBM were not installed and not added. "Same hour yesterday" equals persistence at 24/48/72 h, so it is not listed separately.

Pooled improvement in MAE over persistence across all fold rows (`ml/reports/la_walk_forward_pooled.csv`):

| Horizon | Selected configuration | Pooled | Smog season (Nov–Mar) | Calm months (Apr–Aug) | Folds beating persistence |
|---|---|---|---|---|---|
| 24h | Random Forest · change · extended | +8.3 % | +5.6 % | +14.2 % | 9/10 |
| 48h | HGB (original settings) · change · extended | +9.0 % | +6.0 % | +16.2 % | 9/10 |
| 72h | HGB (regularized) · level · extended | +8.7 % | +4.2 % | +19.6 % | 9/10 |

Ridge (+4 % at 24h, negative at 72h) and the trailing-24h-mean baseline (−4 % to −13 %) were clearly worse. Every model lost badly to persistence in the **Feb 2026** fold (seasonal transition). Choosing the best of ~20 configurations on the same folds inflates these figures by roughly 1–2 points.

## 7. Final test results (`ml/reports/la_test_results.csv`)

Same rows for every method. Deployment gate fixed **before** evaluation: beat persistence on test MAE overall **and** in ≥ 2 of 3 test months.

| Horizon | v2 MAE | v1 MAE | Persistence MAE | v2 R² | v2 vs persistence | Months beaten | Status |
|---|---|---|---|---|---|---|---|
| 24h | **38.32** | 38.46 | 39.22 | 0.53 | **+2.30 %** | 2/3 | **Available** |
| 48h | 45.89 | 47.79 | 44.82 | 0.34 | −2.38 % | 2/3 | Unavailable |
| 72h | 51.79 | 53.95 | 51.41 | 0.21 | −0.73 % | 2/3 | Unavailable |

- v2 beats v1 at every horizon, but only the 24h model beats persistence, and only slightly.
- **No model beats persistence in November 2026** (peak smog) at any horizon.
- v2 does reduce error on high-pollution hours (≥ 150 µg/m³): 24h MAE 54.7 vs 61.1 for persistence.

## 8. Limitations — why accuracy is limited

1. **No weather data.** In Nov–Jan the average 24 h change is 59–73 µg/m³ (vs 14–21 in summer), driven by wind, inversions, fog and rain that PM2.5 history cannot anticipate.
2. **One smog season of history.** October averaged 149 µg/m³ in 2025 but 92 in 2026; November 254 vs 182. Month features learn last year's levels and over-predict this year.
3. **One low-cost sensor** with changing reporting behaviour at high concentrations.
4. **Accuracy depends on the pollution level** (`python ml/src/report_error_bands.py`,
   `ml/reports/error_by_concentration.csv`; walk-forward check in
   `ml/src/investigate_low_bias.py`). Grouped by the PM2.5 reading **when the forecast is
   made** (what a dashboard user sees), MAE improvement over persistence on the test periods:

   | Current PM2.5 | DHA 24h | Model Town 24h | Model Town 48h |
   |---|---|---|---|
   | 12–35 µg/m³ | +17.6 % | +34.4 % | +42.9 % |
   | 35–75 | +1.3 % | +2.3 % | +9.6 % |
   | 75–150 | +5.5 % | +5.6 % | +6.4 % |
   | ≥150 | **−1.5 %** | +8.7 % | +2.0 % |

   (<12 µg/m³ had only 5–20 test rows.) In clean air the models beat persistence, which
   under-predicts because clean air usually gets dirtier. The weak spot is **after very
   polluted hours**: from ≥150 µg/m³ the forecasts overestimate the next day (bias
   +18 to +27 µg/m³), much like persistence; the dashboard disclaimer says so.

   Caution when grouping by the **actual** value instead: any imperfect forecaster then
   looks biased high in the low bands (persistence too), so an earlier reading that the
   models "over-predict clean air" was mostly this artefact. Removing the month features
   did not consistently change the results (walk-forward: DHA +8.3 → +8.4 %, Model Town
   24h +3.0 → +5.4 %, 48h +6.8 → +5.7 %), so the features were kept.

All sensors are low-cost (AirGradient or Hawanama/AirVisual, `isMonitor = false` in
OpenAQ), not reference-grade monitors. AirGradient sensors report 0 in very clean air;
those zeros are kept unchanged (see the data-quality investigation).

Most promising next steps: add meteorological *forecasts* that are available at prediction time (e.g. a free weather API), and re-evaluate after another smog season.

## 9. Live forecasting and the API

- Collector: `ml/src/fetch_learning_alliance_latest.py` (hourly via `~/Library/LaunchAgents/com.sheharzad.lahore-smog-collector.plist`). Writes atomically, rejects data older than 6 hours, never replaces newer data with older data, logs failures to `logs/collector-error.log`.
- `/api/forecast` returns HTTP 503 with the reason when data is missing, stale (> 6 h), invalid, or has too little history. Unavailable horizons return `null` with a `reason`, never a number.

```bash
# Run the collector once by hand
python ml/src/fetch_learning_alliance_latest.py

# Start the API (from backend/)
cd backend && uvicorn main:app --reload

# Check the forecast
curl -s http://127.0.0.1:8000/api/forecast

# LaunchAgent status (exit code is the 2nd column; 0 = last run succeeded)
launchctl list | grep lahore
```

## 10. Retraining and evaluation (v2)

```bash
# 1. Refresh historical data (edit datetime_to in the script first; this
#    rewrites ml/data/raw/learning_alliance_pm25.csv)
python ml/src/collect_learning_alliance.py

# 2. Rebuild features and the chronological split
python ml/src/prepare_learning_alliance.py
python ml/src/split_learning_alliance.py

# 3. Walk-forward experiments on pre-test data (about 1-2 minutes)
python ml/src/la_experiments.py

# 4. Train the selected models on train + validation
#    (edit SELECTED in la_train_final.py if the experiments change)
python ml/src/la_train_final.py

# 5. ONE-TIME test evaluation; sets "available" per horizon in
#    ml/models/learning_alliance_v2_metadata.json
python ml/src/la_evaluate_test.py

# 6. Restart the API so it loads the new models
```

Do not repeat step 5 after changing models in response to its results. When new data extends the series, define a new, later test period first.

The original v1 pipeline (`prepare_learning_alliance_model_data.py`, `train_learning_alliance.py`, `evaluate_learning_alliance.py`) and the Gulberg pipeline are unchanged and still work.

## 11. Tests

```bash
pytest -q
```

Covers exact-timestamp lags, missing hours, past-only rolling windows, exact future targets, no dependence on future data, invalid readings, Lahore local time, split boundaries, saved model feature order, backend/training feature consistency, data freshness, and the `/api/forecast` contract (structure, unavailable horizons, stale/missing/invalid data).

## 12. Stored readings (PostgreSQL) and the History page

Real hourly PM2.5 readings for the 5 dashboard stations are stored in the
`pm25_readings` table (one row per sensor per hour, `UNIQUE (sensor_id,
measured_at)`, timestamps in UTC). Station → OpenAQ sensor mapping lives
in `backend/services/openaq.py` (`STATION_SENSORS`).

```bash
# Create the table (safe to re-run; also creates stations/historical_readings)
cd backend && python -m app.database.init_db && cd ..

# One-off backfill from OpenAQ (about 7 minutes; safe to re-run)
python backend/backfill_readings.py              # from 2025-06-01
python backend/backfill_readings.py 2026-01-01   # from a given date

# Collect the newest readings (re-fetches the last 48 h)
python backend/collect_readings.py
```

- Hourly collection: `~/Library/LaunchAgents/com.sheharzad.lahore-smog-readings.plist`
  runs `collect_readings.py` at :20 past every hour (missed runs happen on wake).
  Logs: `logs/readings-collector.log`, `logs/readings-collector-error.log`.
- API: `GET /api/readings/history/{weekly|monthly|yearly}?station_id=N` (daily or
  monthly averages in Lahore time, each with hours covered) and
  `GET /api/readings/stations`. The old `/api/history/{range}` (sample data) is unchanged.

## 13. Generated files not stored in Git

Raw data, processed datasets, trained `.pkl` models and logs are **not committed**
(see `.gitignore`). They are generated by the scripts below, so a fresh clone must
rebuild them. Model **metadata** (`ml/models/*_metadata.json`) and evaluation
**reports** (`ml/reports/`) *are* committed, so results can be reviewed without
regenerating anything. All commands run from the project root with
`backend/.venv` active; an `OPENAQ_API_KEY` is needed in `ml/.env` and `backend/.env`.

| Excluded | Regenerate with |
|---|---|
| `ml/data/raw/learning_alliance_pm25.csv` | `python ml/src/collect_learning_alliance.py` (edit `datetime_to` first) |
| `ml/data/raw/learning_alliance_pm25_latest.csv` | `python ml/src/fetch_learning_alliance_latest.py` (also runs hourly via LaunchAgent) |
| `ml/data/processed/learning_alliance_*` | `python ml/src/prepare_learning_alliance.py` then `python ml/src/split_learning_alliance.py` |
| `ml/models/learning_alliance_v2_*.pkl` | `python ml/src/la_experiments.py` then `python ml/src/la_train_final.py`. To get the **released** 24h model instead of retraining (as the server does), run `python backend/fetch_models.py`: it downloads the files listed in `ml/models/release_manifest.json` from the `models-la-v2` GitHub Release and checks each SHA-256. The API also re-checks the checksum before loading a model, and refuses a file that does not match. |
| `ml/data/raw/model_town_13192746_pm25.csv` | `python ml/src/station_pipeline.py model_town export` (from PostgreSQL, see section 12) |
| `ml/models/model_town_v2_*.pkl` | `python ml/src/station_pipeline.py model_town experiments` then `... train` |
| Gulberg pipeline (`gulberg_pm25.csv`, `model_*_{24,48,72}h.csv`, `gradient_boosting_*.pkl`) | `collect_data.py` → `prepare_data.py` → `split_data.py` → `prepare_model_data.py {24,48,72}` → `tune_gradient_boosting.py {24,48,72}` (the Gulberg III sensor stopped reporting on 2026-11-26) |
| `pm25_readings` table contents | `python backend/backfill_readings.py` (section 12) |
| `logs/` | Written by the collectors at run time |

**Do not re-run the one-time test evaluations** (`la_evaluate_test.py`,
`station_pipeline.py … evaluate`) just to regenerate files: the committed reports and
metadata already hold those results, and re-running them after any change would turn
the held-out test sets into tuning data. Re-training reproduces the committed models
because every model uses a fixed `random_state`, but OpenAQ may revise past data, so
regenerated datasets can differ slightly from the originals.
