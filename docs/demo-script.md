# Demo video: script and recording plan

Target length: **about 5 minutes**. Record at 1440×900 or larger, browser zoom 100%,
with notifications turned off.

## Before recording (10 minutes)

1. Make sure the data is fresh:
   ```bash
   backend/.venv/bin/python backend/collect_readings.py
   ```
   The Overview status strip should say "All 5 sensors are current". If it doesn't, wait
   for the next hourly run. Don't record with stale data; the app will (correctly) show it
   as stale.
2. Start Ollama and warm up the model. The first answer takes about 10 s while it loads.
   ```bash
   ollama serve        # skip if it's already running
   ollama run llama3.2 "hello" >/dev/null
   ```
3. Start the app: `./scripts/dev.sh`, then open http://localhost:5173.
4. Open these tabs in order: Overview, Lahore Map, Historical Data, Smog Assistant, About,
   the GitHub repository (README), and `http://127.0.0.1:8000/docs`.
5. Ask one assistant question off camera, so the model is loaded.
6. Have a terminal ready with `cd backend && .venv/bin/python -m pytest -q` typed in.

Speak to what is on screen; the numbers will be whatever the live data shows that day.
Don't read out numbers from this script.

---

## 1. The problem (0:00–0:30)

**Screen:** Overview page.

> "Every winter, Lahore has some of the most polluted air in the world. Daily PM2.5
> levels of a few hundred micrograms per cubic metre are common, while the WHO guideline
> is fifteen. I built the Lahore Smog Forecaster to answer two questions: can open data
> from low-cost sensors give an honest picture of current conditions, and can a model
> predict tomorrow better than simply assuming it will be like today?"

## 2. Dashboard overview (0:30–1:10)

**Screen:** Overview, pointing at the data-status strip, then the stat cards.

> "This is the dashboard. Readings come from five OpenAQ sensors across Lahore, collected
> every hour into PostgreSQL. This strip shows how current each sensor's data is. The app
> never presents old data as current: each reading has its measurement time and a
> freshness label, and missing hours are counted."

Point at the latest reading, the 24-hour average and the 7-day peak.

## 3. Live station readings (1:10–1:35)

**Screen:** Lahore Map, then hover over a marker.

> "The map shows the latest reading for each area. Two areas don't have a sensor inside
> them, so the nearest one is used and labelled as a proxy. All five are low-cost sensors,
> not reference monitors, and the app says so."

## 4. Historical charts (1:35–1:55)

**Screen:** Historical Data. Switch from weekly to monthly, and change the station.

> "The history comes from the stored hourly readings. Each point shows how many hours of
> data it's based on, so gaps are visible rather than hidden."

## 5. The forecast (1:55–2:35)

**Screen:** Overview, forecast section.

> "This is the 24-hour forecast for the Learning Alliance sensor in DHA. It comes from a
> random forest trained on that sensor's history: recent readings, rolling averages and
> time of day, week and year. The 48- and 72-hour forecasts are marked unavailable,
> because on held-out data those models didn't beat the simple baseline. Instead of
> showing a number I can't support, the API returns null with the reason."

## 6. Model performance and limitations (2:35–3:15)

**Screen:** About page, the accuracy section. Optionally, the README results table.

> "I evaluated the model honestly. It was compared against persistence, which assumes the
> level in 24 hours equals the level now. On test data it hadn't seen, from September to
> November, its average error was 38.3 against 39.2 for persistence: about 2 percent
> better. It beat the baseline in two of three months, but not in November, the worst
> smog month. The main reason is that it doesn't use weather yet, and weather drives most
> day-to-day change in winter. So I present it as an experimental forecast for one sensor,
> not a citywide prediction."

## 7. The AI assistant (3:15–4:15)

**Screen:** Smog Assistant. Click, in order:

1. **"Which monitored station has the highest reading?"**
   > "The assistant answers from the project's own data. Code gathers the facts, a
   > language model running locally through Ollama writes the answer, and every number
   > is checked against the data. Here it gives the reading and when it was measured."
2. **"Why is the 72-hour forecast unavailable?"**
   > "It explains the real reason instead of inventing a forecast."
3. Type **"What is the PM2.5 at Lahore airport?"**
   > "It isn't monitored, so it says it has no data rather than guessing."
4. Type **"Is it safe to go jogging?"**
   > "Health questions never go to the language model. It shows the readings and their
   > categories and makes clear this isn't health advice."

Point at the green "Checked against the data" badge, the sources with timestamps, and the
disclaimer.

> "In testing, the check caught the small model attaching the wrong air quality category
> to a reading, so answers like that are replaced with one built directly from the data.
> It all runs on this laptop: no paid API, and nothing leaves the machine."

## 8. Architecture and engineering (4:15–4:45)

**Screen:** README architecture diagram, then the terminal running the tests, then the
API docs page.

> "Under the hood: a FastAPI backend, PostgreSQL, a scikit-learn model whose file is
> checksum-verified before loading, a React and TypeScript frontend, and an hourly
> collector that retries temporary failures and logs every run. There are about 270
> automated tests across the backend, the ML code and the frontend, run in GitHub Actions
> on every pull request."

## 9. Technology stack (4:45–4:55)

**Screen:** README technology table.

> "React, TypeScript and Vite on the front end; Python, FastAPI and PostgreSQL behind
> it; pandas and scikit-learn for the model; and Ollama for the local assistant."

## 10. Closing (4:55–5:15)

**Screen:** Overview.

> "The next step is adding weather forecasts as features, using only the forecasts
> available at prediction time, and judging the result on a new, untouched winter
> period. Thanks for watching. The code and the full evaluation are on GitHub."

---

## Recording tips

- Use a screen recorder with a cursor highlight (macOS: Cmd+Shift+5, or OBS).
- Record each section separately, then join them. It's easier to redo one part.
- If an assistant answer comes back as "Answered directly from the data", that's fine to
  show: it demonstrates the safety fallback. Say so briefly.
- Keep the terminal font large (at least 16 pt) for the test run.
- Don't show `backend/.env` or any terminal output that prints configuration.
