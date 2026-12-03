import logging
import os

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg import Error as PsycopgError

from database import get_db_connection
from errors import register_error_handlers
from schemas import HistoryResponse, StationsResponse, SummaryResponse

import pandas as pd

from services import assistant, assistant_tools, data_status, la_forecast_service, openaq, readings_history

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

app = FastAPI(
    title="Lahore Smog Forecaster API",
    description="Backend API for Lahore air quality monitoring",
    version="1.0.0",
)

# Local development servers (Vite dev and preview); used when ALLOWED_ORIGINS
# is not set, so local development works without any configuration.
DEFAULT_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:4174",
    "http://127.0.0.1:4174",
]


def allowed_origins(value: str | None) -> list[str]:
    """Parse ALLOWED_ORIGINS: exact origins separated by commas.

    Unset or empty means the local development defaults. A wildcard is never
    accepted, so a misconfiguration cannot open the API to every site.
    """
    if not value or not value.strip():
        return DEFAULT_ALLOWED_ORIGINS
    origins = []
    for origin in value.split(","):
        origin = origin.strip().rstrip("/")
        if not origin:
            continue
        if "*" in origin:
            logging.getLogger("lahore_api").warning(
                "Ignoring wildcard CORS origin %r; list exact origins instead", origin
            )
            continue
        origins.append(origin)
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(os.getenv("ALLOWED_ORIGINS")),
    # The dashboard sends no cookies or credentials.
    allow_credentials=False,
    allow_methods=["GET", "POST"],  # POST only for /api/assistant
    allow_headers=["*"],
)

# Database errors, bad input and unexpected crashes are all turned into
# consistent JSON responses in errors.py, so endpoints don't need try/except.
register_error_handlers(app)


@app.get("/")
def home():
    return {"message": "Welcome to Lahore Smog Forecaster API", "status": "running"}


@app.get("/livez")
def liveness():
    """Lightweight liveness check: the process is up and answering.

    Does not touch the database, so a hosting platform's restart check is not
    tripped by a database outage. Use /health for readiness (database too).
    """
    return {"status": "alive"}


@app.get("/health")
def health_check():
    """Report whether the API and the database are both reachable."""
    try:
        with get_db_connection() as connection:
            connection.execute("SELECT 1;")
    except (PsycopgError, RuntimeError):
        logging.getLogger("lahore_api").warning("Health check: database unreachable")
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unavailable"},
        )

    return {"status": "healthy", "database": "connected"}


@app.get("/api/status")
def get_data_status():
    """How current each sensor's stored readings are, and when the collector last stored one.

    A database error becomes the standard 503 response (errors.py).
    """
    with get_db_connection() as connection:
        return data_status.load_status(connection)


@app.get("/api/stations", response_model=StationsResponse)
def get_stations():
    with get_db_connection() as connection:
        cursor = connection.cursor()

        cursor.execute("""
            SELECT id, name, neighbourhood, pm25, status, lat, lng
            FROM stations
            ORDER BY id;
        """)

        rows = cursor.fetchall()
        cursor.close()

    stations_data = [
        {
            "id": row[0],
            "name": row[1],
            "neighbourhood": row[2],
            "pm25": row[3],
            "status": row[4],
            "lat": row[5],
            "lng": row[6],
        }
        for row in rows
    ]

    return {
        "data_type": "database",
        "count": len(stations_data),
        "stations": stations_data,
    }


@app.get("/api/summary", response_model=SummaryResponse)
def get_summary():
    with get_db_connection() as connection:
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE status = 'Online'),
                COUNT(*) FILTER (WHERE status = 'Offline'),
                COALESCE(ROUND(AVG(pm25)::numeric, 2), 0)
            FROM stations;
        """)

        row = cursor.fetchone()
        cursor.close()

    return {
        "data_type": "database",
        "total_stations": row[0],
        "online_stations": row[1],
        "offline_stations": row[2],
        "average_pm25": float(row[3]),
    }


@app.get("/api/history/{time_range}", response_model=HistoryResponse)
def get_history(time_range: str):
    # Keep the original API contract: invalid ranges return HTTP 400.
    if time_range not in ("weekly", "monthly", "yearly"):
        raise HTTPException(
            status_code=400,
            detail="Invalid time range. Use weekly, monthly, or yearly.",
        )

    with get_db_connection() as connection:
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT label, pm25
            FROM historical_readings
            WHERE time_range = %s
            ORDER BY id;
            """,
            (time_range,),
        )

        rows = cursor.fetchall()
        cursor.close()

    readings = [{"day": row[0], "pm25": row[1]} for row in rows]

    return {
        "data_type": "database",
        "time_range": time_range,
        "count": len(readings),
        "readings": readings,
    }

def forecast_sensor_readings() -> pd.DataFrame:
    """Recent readings of the forecast sensor, from PostgreSQL."""
    with get_db_connection() as connection:
        return la_forecast_service.load_readings(connection)


class AssistantQuestion(BaseModel):
    question: str = Field(min_length=2, max_length=500)


@app.post("/api/assistant")
def ask_assistant(body: AssistantQuestion):
    """Answer a question from the project's own data (local model via Ollama).

    Facts are gathered by code; the answer is checked against them, and a
    template answer from the same facts is used if the model is unavailable
    or its answer cannot be verified. Read-only: nothing is stored.
    """
    with get_db_connection() as connection:
        facts = assistant_tools.gather_facts(connection)
    return assistant.answer(body.question.strip(), facts)


@app.get("/api/forecast")
def get_forecast():
    """PM2.5 forecasts for the Learning Alliance (DHA) sensor.

    Horizons that failed the held-out test gate are returned as null with
    a reason, never as a number.
    """

    readings = forecast_sensor_readings()
    if readings.empty:
        raise HTTPException(
            status_code=503,
            detail="Latest air quality data is unavailable.",
        )

    # Stale, incomplete or invalid readings are a data problem, not a
    # server bug: return 503 with the reason so the dashboard can show it.
    try:
        return la_forecast_service.forecast(readings)
    except la_forecast_service.ModelFilesMissing as exc:
        logging.getLogger("lahore_api").error("Forecast unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Forecast unavailable: the trained model files are missing or failed verification.",
        ) from exc
    except ValueError as exc:
        logging.getLogger("lahore_api").warning("Forecast unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail=f"Forecast unavailable: {exc}",
        ) from exc

@app.get("/api/readings/daily")
def get_daily_readings(days: int = 7):
    """Daily average PM2.5 from real OpenAQ readings (Learning Alliance sensor).

    Unlike /api/history (sample data seeded into PostgreSQL), these are
    actual sensor readings, refreshed hourly by the collector.
    """
    if not 1 <= days <= 10:
        raise HTTPException(status_code=400, detail="days must be between 1 and 10.")

    readings = forecast_sensor_readings()
    if readings.empty:
        raise HTTPException(
            status_code=503,
            detail="Recent air quality readings are unavailable.",
        )

    try:
        return la_forecast_service.daily_averages(readings, days)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Recent readings unavailable: {exc}",
        ) from exc


@app.get("/api/sensor-summary")
def get_sensor_summary():
    """Headline stats from real OpenAQ readings (Learning Alliance sensor).

    /api/summary (sample stations seeded into PostgreSQL) is unchanged.
    """
    readings = forecast_sensor_readings()
    if readings.empty:
        raise HTTPException(
            status_code=503,
            detail="Recent air quality readings are unavailable.",
        )

    try:
        return la_forecast_service.sensor_summary(readings)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Sensor summary unavailable: {exc}",
        ) from exc


@app.get("/api/openaq/stations")
def get_openaq_stations():
    """Dashboard stations with their latest real OpenAQ PM2.5 reading.

    Station names and coordinates come from the existing stations table
    (read-only). Readings are cached for openaq.CACHE_TTL_SECONDS, so
    frequent dashboard refreshes don't multiply OpenAQ requests. Each
    reading keeps its measurement time and a status of live, stale
    (older than openaq.STALE_AFTER_HOURS) or unavailable.
    """
    with get_db_connection() as connection:
        rows = connection.execute(
            "SELECT id, name, neighbourhood, lat, lng FROM stations ORDER BY id;"
        ).fetchall()

    readings, fetched_at = openaq.get_cached_readings()
    by_station = {reading.station_id: reading for reading in readings}

    stations = []
    for station_id, name, neighbourhood, lat, lng in rows:
        info = openaq.STATION_SENSORS.get(station_id)
        reading = by_station.get(station_id)

        stations.append({
            "id": station_id,
            "name": name,
            "neighbourhood": neighbourhood,
            "lat": lat,
            "lng": lng,
            "sensor_id": info["sensor_id"] if info else None,
            "source_name": openaq.source_label(info) if info else None,
            "pm25": reading.pm25 if reading else None,
            "measured_at": reading.measured_at if reading else None,
            "age_hours": reading.age_hours if reading else None,
            "status": reading.status if reading else "unavailable",
            "error": reading.error if reading else "No OpenAQ sensor is mapped to this station.",
            **openaq.sensor_details(info),
        })

    counts = {status: sum(s["status"] == status for s in stations)
              for status in ("live", "stale", "unavailable")}

    return {
        "data_source": "OpenAQ",
        "fetched_at": fetched_at.isoformat(),
        "cache_ttl_seconds": openaq.CACHE_TTL_SECONDS,
        "stale_after_hours": openaq.STALE_AFTER_HOURS,
        "counts": counts,
        "stations": stations,
    }


@app.get("/api/readings/history/{time_range}")
def get_readings_history(time_range: str, station_id: int = 2):
    """Real PM2.5 history for one station from stored OpenAQ readings.

    weekly: last 7 days (daily averages) · monthly: last 30 days (daily)
    · yearly: last 12 months (monthly averages). Days and months follow
    Lahore local time. /api/history/{range} (sample data) is unchanged.
    """
    if time_range not in readings_history.HISTORY_RANGES:
        raise HTTPException(
            status_code=400,
            detail="Invalid time range. Use weekly, monthly, or yearly.",
        )

    with get_db_connection() as connection:
        station = connection.execute(
            "SELECT id, name, neighbourhood FROM stations WHERE id = %s",
            (station_id,),
        ).fetchone()

        if station is None:
            raise HTTPException(status_code=404, detail=f"Station {station_id} not found.")

        # Only the station's current sensor: readings from a sensor it used
        # before (e.g. Gulberg III before the CERP Office proxy) are not mixed in
        info = openaq.STATION_SENSORS.get(station_id)
        if info is None:
            raise HTTPException(
                status_code=404,
                detail=f"No OpenAQ sensor configured for station {station_id}.",
            )

        # Must stay inside the "with" block: the connection closes after it
        result = readings_history.history(
            connection,
            station_id,
            time_range,
            sensor_id=info["sensor_id"],
        )

    return {
        "data_source": "OpenAQ",
        "station": {
            "id": station[0],
            "name": station[1],
            "neighbourhood": station[2],
            "sensor_id": info["sensor_id"] if info else None,
            "source_name": openaq.source_label(info) if info else None,
            **openaq.sensor_details(info),
        },
        **result,
    }


@app.get("/api/readings/stations")
def get_readings_stations():
    """Stations that have stored readings, for the History page selector."""
    with get_db_connection() as connection:
        rows = connection.execute(
            """
            SELECT s.id, s.name, COUNT(r.id), MIN(r.measured_at), MAX(r.measured_at)
            FROM stations s
            LEFT JOIN pm25_readings r ON r.station_id = s.id
            GROUP BY s.id, s.name
            ORDER BY s.id
            """
        ).fetchall()

    return {
        "stations": [
            {
                "id": row[0],
                "name": row[1],
                "source_name": openaq.source_label(openaq.STATION_SENSORS[row[0]])
                if row[0] in openaq.STATION_SENSORS else None,
                **openaq.sensor_details(openaq.STATION_SENSORS.get(row[0])),
                "readings": row[2],
                "first_reading": row[3].isoformat() if row[3] else None,
                "last_reading": row[4].isoformat() if row[4] else None,
            }
            for row in rows
        ]
    }
