# Lahore Smog Forecaster

A full-stack air quality project for Lahore, Pakistan: it collects hourly PM2.5 readings
from five OpenAQ sensors into PostgreSQL, shows them on a React dashboard, makes an
**experimental 24-hour forecast** with a scikit-learn model, and answers questions through
an **AI assistant grounded in the project's own data**, running on a local language model.

Everything runs locally on a laptop with free, open-source tools. It is a personal
engineering project, not an official air quality service.

![Overview dashboard](docs/screenshots/overview.png)

## Contents

1. [The problem](#the-problem)
2. [What it does](#what-it-does)
3. [Architecture](#architecture)
4. [Technology](#technology)
5. [Running it locally](#running-it-locally)
6. [Data collection](#data-collection)
7. [Forecasting: method and results](#forecasting-method-and-results)
8. [The smog assistant](#the-smog-assistant)
9. [Testing](#testing)
10. [Limitations](#limitations)
11. [Future work](#future-work)

## The problem

Every winter Lahore has some of the worst air in the world: daily PM2.5 averages of
200–500 µg/m³ are common, against a WHO 24-hour guideline of 15 µg/m³. Official monitors
are few, and public data is scattered. This project asks two questions:

- Can open data from low-cost sensors give a clear, honest picture of current conditions?
- Can a model forecast the next day better than simply assuming tomorrow equals today?

The answer to the second, so far, is "only slightly", and the app says so.

## What it does

| Page | What it shows |
|---|---|
| **Overview** | Latest reading, 24-hour and 7-day averages, the 24-hour forecast, and a data-freshness strip for every sensor |
| **Live Monitoring / Map** | Latest OpenAQ readings for each area, marked live, stale or unavailable |
| **Historical Data** | Daily and monthly averages from the stored readings, with gaps shown as gaps |
| **Smog Assistant** | Answers questions from the stored data, the forecast and the model evaluation |
| **About** | Data sources, model accuracy and limitations |

**Rules the app follows throughout:**
- Old data is never shown as current. Every reading carries its measurement time and a
  freshness label. The forecast is withheld (HTTP 503 with the reason) if its sensor's
  newest reading is more than 6 hours old.
- The 48- and 72-hour forecasts did not beat the persistence baseline on held-out data,
  so the API returns `null` for them with a reason, and the dashboard marks them
  unavailable. No number is ever filled in.

| Smog assistant | Mobile |
|---|---|
| ![Smog assistant](docs/screenshots/assistant.png) | ![Mobile overview](docs/screenshots/overview-mobile.png) |

![Historical data](docs/screenshots/history.png)

## Architecture

```mermaid
flowchart LR
    OA[OpenAQ v3 API] -->|hourly, 48 h re-check| COL[Collector<br/>collect_readings.py<br/>launchd, minute 20]
    COL --> DB[(PostgreSQL<br/>pm25_readings)]
    DB --> API[FastAPI backend]
    OA -->|live map, cached 10 min| API
    MODEL[Random forest 24h<br/>.pkl, SHA-256 checked] --> API
    API --> UI[React + Vite dashboard]
    API <-->|facts in, answer out| LLM[Ollama<br/>llama3.2, local]
    UI -->|/api/assistant| API
```

| Path | Responsibility |
|---|---|
| `backend/main.py` | REST API (FastAPI) |
| `backend/services/` | OpenAQ client, stored-reading history, forecast, data status, assistant |
| `backend/collect_readings.py` | Hourly collector: fetch, validate, store; retries; run log |
| `ml/src/` | Data collection, feature engineering, training and evaluation scripts |
| `ml/models/` | Model metadata (committed) and model files (downloaded, not in Git) |
| `ml/reports/` | Evaluation results (CSV) |
| `frontend/src/` | React pages, components and API client |

Main endpoints: `GET /api/forecast`, `GET /api/sensor-summary`, `GET /api/readings/daily`,
`GET /api/readings/history/{weekly|monthly|yearly}`, `GET /api/openaq/stations`,
`GET /api/status`, `POST /api/assistant`, `GET /health`, `GET /livez`.
Interactive docs at `http://127.0.0.1:8000/docs` when running.
(`/api/stations`, `/api/summary` and `/api/history/*` serve the original sample data from
the first version of the project and are not used by the dashboard.)

## Technology

| Layer | Tools |
|---|---|
| Frontend | React 19, TypeScript, Vite, Recharts, Leaflet, Axios, Vitest |
| Backend | Python 3.15, FastAPI, psycopg 3, httpx, pytest |
| Data | PostgreSQL 17, OpenAQ v3 API |
| Machine learning | pandas, NumPy, scikit-learn 1.9.1, joblib |
| AI assistant | Ollama with `llama3.2` (runs locally, no paid API) |
| Automation | macOS launchd (hourly collector), GitHub Actions CI |

## Running it locally

### Prerequisites

- Python 3.15, Node.js 22+, PostgreSQL 17
- A free OpenAQ API key: https://explore.openaq.org/register
- Optional, for the assistant: [Ollama](https://ollama.com) and `ollama pull llama3.2`
  (about 2 GB). Without it the assistant still answers, directly from the data.

### 1. Install

```bash
git clone https://github.com/sheharzad-developer/lahore-smog-forecaster.git
cd lahore-smog-forecaster

python3.15 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements-dev.txt

(cd frontend && npm install)
```

All Python packages are pinned. `backend/requirements.txt` is enough to run the API and
collector, `ml/requirements.txt` adds the training tools, and `requirements-dev.txt`
installs both plus pytest. scikit-learn is pinned to the version that trained the model,
because a saved model only loads reliably with that version.

### 2. Configure

```bash
cp backend/.env.example backend/.env      # then edit: PostgreSQL password, OpenAQ key
cp frontend/.env.example frontend/.env
```

`backend/.env` uses placeholders like these. Never commit the real file.

```ini
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/lahore_smog
OPENAQ_API_KEY=YOUR_OPENAQ_API_KEY
```

### 3. Database and data

```bash
cd backend
.venv/bin/python -m app.database.init_db      # creates the database and tables
.venv/bin/python backfill_readings.py         # loads history from OpenAQ since 2025-06-01 (several minutes)
cd ..
```

### 4. Model file

The trained model is not stored in Git. Download it from the project's GitHub Release
(the script checks its SHA-256 checksum before using it):

```bash
backend/.venv/bin/python backend/fetch_models.py
```

### 5. Start

```bash
./scripts/dev.sh
```

The script checks the setup (Python environment, `.env`, PostgreSQL, model file, Ollama,
free ports), then starts the backend on http://127.0.0.1:8000 and the dashboard on
http://localhost:5173. Press Ctrl+C to stop both.

## Data collection

`backend/collect_readings.py` runs every hour at minute 20, via a macOS LaunchAgent on the
development machine (cron works too). Each run:

- fetches the **last 48 hours** for each sensor, because OpenAQ often publishes readings
  late and the laptop may have been asleep. Hours already stored are skipped (a unique key
  on sensor and hour), so runs can be repeated safely;
- **validates** every record (value present, numeric, non-negative, unit µg/m³, timestamp
  present) and counts rejections by reason;
- **retries** temporary failures (network errors, timeouts, rate limits, OpenAQ server
  errors) after 5 s and 20 s. If OpenAQ can't be reached at all, the remaining sensors are
  skipped instead of each waiting;
- prints one summary line, explains failures by type with what to do, and appends a JSON
  record to `logs/collector-runs.jsonl`.

`GET /api/status` (shown on the Overview page) reports each sensor's newest reading, its
age, a freshness label, missing hours in the last 24 hours and 7 days, and when the
collector last stored a new reading.

**Monitored sensors** (all low-cost, none reference-grade):

| Area | OpenAQ sensor | ID | Instrument |
|---|---|---|---|
| Gulberg III | CERP Office (nearest sensor, used as a proxy) | 14671539 | Hawanama AirVisual |
| DHA | Learning Alliance Intl. DHA (**used by the forecast**) | 13154528 | AirGradient Open Air |
| Johar Town | Johar Town B LHE | 14671552 | Hawanama AirVisual |
| Model Town | Model Town | 13192746 | AirGradient Open Air |
| Walled City | Civil Secretariat (about 2 km away, used as a proxy) | 13153587 | AirGradient Open Air |

The original Gulberg III sensor (13238783) stopped reporting on 26 November 2026. Its
history is kept separately and is not merged with the replacement.

## Forecasting: method and results

Full details: [ml/README.md](ml/README.md).

- **Target:** PM2.5 at the Learning Alliance (DHA) sensor 24, 48 and 72 hours ahead.
- **Features (19):** current reading, lags (1, 3, 6, 24 h), rolling means (3 h to 1 week),
  24-hour variability, recent changes, and sine/cosine of hour, weekday and month. Every
  feature uses only readings available at prediction time, on a complete hourly grid, so
  a missing hour becomes a missing value, never the wrong hour's value.
- **Validation:** a chronological split with 72-hour gaps at each boundary. Models were
  chosen by walk-forward evaluation over training data only (10 monthly folds, Nov 2025 –
  Aug 2026). Every model was compared with **persistence** (assume the level in 24 hours
  equals the level now).
- **Deployment gate, fixed before testing:** beat persistence on test MAE overall and in at
  least 2 of 3 test months.

**Held-out test results (9 Sept – 26 Nov 2026):**

| Horizon | Model MAE (µg/m³) | Persistence MAE | Improvement | R² | Months beaten | Status |
|---|---|---|---|---|---|---|
| 24 h | **38.32** | 39.22 | **+2.3 %** | 0.53 | 2/3 | Available |
| 48 h | 45.89 | 44.82 | −2.4 % | 0.34 | 2/3 | Unavailable |
| 72 h | 51.79 | 51.41 | −0.7 % | 0.21 | 2/3 | Unavailable |

The 24-hour model was 8.3 % better than persistence in walk-forward checks, but only 2.3 %
better on the test period, and **no model beat persistence in November 2026**, the
heaviest smog month. The 24-hour forecast is shown as an experimental prediction for one
sensor, with that context.

**Model integrity:** only the released 24-hour model file is loaded, and only after its
SHA-256 checksum matches `ml/models/release_manifest.json` (loading a pickle runs code).

## The smog assistant

```mermaid
sequenceDiagram
    participant U as Dashboard
    participant A as FastAPI /api/assistant
    participant D as PostgreSQL + model
    participant L as Ollama (local llama3.2)
    U->>A: question
    A->>D: gather facts with code
    D-->>A: readings + times, freshness, 7-day trend, forecast, evaluation
    A->>L: facts + question + rules
    L-->>A: short answer
    A->>A: check every number and category against the facts
    A-->>U: answer, sources with timestamps, disclaimer
```

- **The model never looks anything up or calculates.** Code gathers the facts: readings
  with measurement times and freshness, the highest *fresh* reading, 7-day daily averages
  and percentage changes, the forecast or the reason it is unavailable, the model's
  evaluation and limitations, and labelled general background (what PM2.5 is, causes of
  smog).
- **Every answer is checked.** Each number must appear in the facts (rounding allowed), and
  any air quality category named must be one the code computed for a current reading. If
  a check fails, the answer is too long, or Ollama isn't running, the response is built
  directly from the facts and labelled as such.
- **Health questions** ("is it safe to go jogging?") never go to the language model: they
  get the current readings, their US EPA categories and a clear statement that this is not
  health advice.
- **Private and free:** nothing leaves the machine; no API key or paid service is needed.
- Every response includes its sources with timestamps and an informational-only
  disclaimer.

`llama3.2` (3B parameters) was chosen because it runs quickly on a laptop (1–3 s per answer
once loaded). In testing, the checks caught it attaching the wrong air quality category to
a reading, which is why the category check and the health-question rule exist. A larger
model can be used with `OLLAMA_MODEL` in `backend/.env`.

## Testing

```bash
cd backend && .venv/bin/python -m pytest -q        # backend (needs PostgreSQL)
cd .. && backend/.venv/bin/python -m pytest -q ml/tests
cd frontend && npm test && npm run build
```

- **Backend (220 tests):** forecast API and the `null` horizons, model loading and checksum
  refusal, feature order and inference consistency, data freshness, missing and invalid
  readings, OpenAQ failures and retries, the collector run log, data status, CORS, and the
  assistant: grounding checks, refusing invented numbers and wrong categories, fallback
  when Ollama is down, stale data, missing forecasts, unknown places. Database tests use
  fake sensor IDs inside rolled-back transactions.
- **ML (35 tests):** feature engineering and train/serve consistency.
- **Frontend (12 tests):** loading, error and retry states, stale and missing data,
  unavailable forecast horizons, and the assistant page.
- **CI (GitHub Actions):** backend and ML tests against a PostgreSQL service, and the
  frontend type check, build and tests, on every pull request.

## Limitations

- **One low-cost sensor** drives the forecast. It is not a citywide prediction, and
  low-cost optical sensors are less precise than reference monitors, especially in humid
  or foggy air.
- **No weather data yet**, although wind, inversions, fog and rain drive most of the
  day-to-day change in winter.
- **Errors of tens of µg/m³** are normal. After very polluted hours (150 µg/m³ or more) the
  forecast tends to overestimate the next day.
- **Only about one smog season of history.**
- **The held-out test period has now been used**, so it cannot be reused for tuning.
- **Proxies:** Gulberg III and Walled City use the nearest available sensors.
- **Runs locally:** collection depends on the laptop being awake (gaps under 48 hours fill
  in automatically; longer ones need `backfill_readings.py`).
- **Nothing here is medical or public-health advice.**

## Future work

1. **Weather forecasts as features.** The plan:
   - use Open-Meteo's archive of past forecasts (free for non-commercial use, no key, CC BY
     4.0), so each feature is the forecast that was *available at prediction time*, never
     the weather that actually happened;
   - candidate features: wind speed and direction, boundary-layer height, humidity,
     temperature, precipitation, pressure;
   - compare with persistence by walk-forward evaluation on existing data, then judge once
     on a **new, untouched period (December 2026 – February 2027)**.
2. Re-evaluate the 48- and 72-hour models on that new period. They stay unavailable unless
   they beat persistence.
3. Forecasts for more sensors (a Model Town pipeline already exists in `ml/src/station_pipeline.py`).
4. Optional hosting: a production Dockerfile exists on a separate branch.

## Data and credits

Air quality data from [OpenAQ](https://openaq.org), originally from sensors operated by
The Urban Unit (AirGradient) and the Pakistan Air Quality Initiative (Hawanama/AirVisual).
PM2.5 categories: US EPA (2024). Map tiles © OpenStreetMap contributors.
