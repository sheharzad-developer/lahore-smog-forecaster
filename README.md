# Lahore Smog Forecaster

**Live PM2.5 monitoring, an experimental 24-hour forecast, and an AI assistant that answers
only from real sensor data, for one of the most polluted cities in the world.**

React · TypeScript · FastAPI · PostgreSQL · scikit-learn · Ollama (local LLM) · GitHub Actions

![Overview dashboard](docs/screenshots/overview.png)

<!-- Demo video: replace VIDEO_URL and uncomment.
## Demo

▶️ [Watch the 5-minute demo](VIDEO_URL)
-->

## Highlights

- **Real data, collected hourly:** PM2.5 from 5 OpenAQ sensors across Lahore, stored in
  PostgreSQL (about 58,000 hourly readings since June 2025). The collector validates every
  record, re-checks the last 48 hours for late data, and retries network failures.
- **Never shows old data as current:** every reading carries its measurement time and a
  freshness label, and the forecast is withheld when its data is more than 6 hours old.
- **Honest machine learning:** the 24-hour model was evaluated against a persistence
  baseline on held-out data and shipped with its real result. The 48- and 72-hour models
  failed that test, so the app shows them as unavailable rather than inventing numbers.
- **Grounded AI assistant:** code gathers the facts, a local LLM (Ollama) writes the
  answer, and every number and air quality category is checked against the data before
  it's shown. No paid API, and nothing leaves the machine.
- **Tested:** about 270 automated tests (backend, ML and frontend), run in GitHub Actions on
  every pull request.

## Screenshots

| Smog assistant | Live map |
|---|---|
| ![Smog assistant](docs/screenshots/assistant.png) | ![Lahore map](docs/screenshots/map.png) |

| Historical data | Mobile |
|---|---|
| ![Historical data](docs/screenshots/history.png) | ![Mobile overview](docs/screenshots/overview-mobile.png) |

## Forecast results

Held-out test period, 9 September – 26 November 2026, at the Learning Alliance (DHA) sensor.
"Persistence" assumes the level in 24 hours equals the level now.

| Horizon | Model error (MAE, µg/m³) | Persistence | Improvement | Shown in app |
|---|---|---|---|---|
| 24 h | **38.32** | 39.22 | **+2.3 %** | Yes, as an experimental forecast |
| 48 h | 45.89 | 44.82 | −2.4 % | No: marked unavailable |
| 72 h | 51.79 | 51.41 | −0.7 % | No: marked unavailable |

The 24-hour model is only slightly better than persistence, and no model beat it in November
2026, the worst smog month. The main missing ingredient is weather data, which is the next
step. Full methodology: [ml/README.md](ml/README.md).

## Architecture

```mermaid
flowchart LR
    OA[OpenAQ API] -->|hourly| COL[Collector]
    COL --> DB[(PostgreSQL)]
    DB --> API[FastAPI]
    MODEL[scikit-learn model<br/>checksum-verified] --> API
    API --> UI[React dashboard]
    API <-->|facts in, checked answer out| LLM[Ollama, local]
```

More detail on each part: [docs/technical-details.md](docs/technical-details.md).

## Run it locally

You need Python 3.15, Node.js 22+, PostgreSQL 17 and a free
[OpenAQ API key](https://explore.openaq.org/register). Ollama is optional for the assistant;
without it, answers come directly from the data.

```bash
git clone https://github.com/sheharzad-developer/lahore-smog-forecaster.git
cd lahore-smog-forecaster

python3.15 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements-dev.txt
(cd frontend && npm install)

cp backend/.env.example backend/.env      # add your PostgreSQL password and OpenAQ key
cp frontend/.env.example frontend/.env

(cd backend && .venv/bin/python -m app.database.init_db && .venv/bin/python backfill_readings.py)
backend/.venv/bin/python backend/fetch_models.py   # downloads the model, checks its SHA-256

ollama pull llama3.2                               # optional, for the assistant
./scripts/dev.sh                                   # checks the setup, starts everything
```

Then open http://localhost:5173. API docs are at http://127.0.0.1:8000/docs.

## Tests

```bash
(cd backend && .venv/bin/python -m pytest -q)       # 220 tests (needs PostgreSQL)
backend/.venv/bin/python -m pytest -q ml/tests      # 35 tests
(cd frontend && npm test)                           # 12 tests
```

## Limitations

- The forecast uses **one low-cost sensor**. It is not a citywide prediction.
- **No weather data yet**, so errors of tens of µg/m³ are normal.
- Two areas (Gulberg III, Walled City) use the **nearest available sensor** as a proxy.
- It runs locally, so collection pauses while the laptop sleeps (gaps under 48 hours fill
  in automatically).
- **Not medical or public-health advice.**

## Documentation

| Document | Contents |
|---|---|
| [docs/technical-details.md](docs/technical-details.md) | Architecture, data collection, forecasting method, assistant safeguards, testing, future work |
| [ml/README.md](ml/README.md) | Data quality, features, validation, experiments, full results, retraining |
| [docs/demo-script.md](docs/demo-script.md) | Script and recording plan for the demo video |

## Links

<!-- Replace and uncomment when ready:
- Demo video: VIDEO_URL
- LinkedIn post: LINKEDIN_POST_URL
- Portfolio: PORTFOLIO_URL
-->
- Source code: https://github.com/sheharzad-developer/lahore-smog-forecaster

## Data and credits

Air quality data from [OpenAQ](https://openaq.org), from low-cost sensors operated by
The Urban Unit (AirGradient) and the Pakistan Air Quality Initiative (Hawanama/AirVisual).
PM2.5 categories: US EPA (2024). Map tiles © OpenStreetMap contributors.
