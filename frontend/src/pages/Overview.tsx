import { useCallback, useEffect, useState } from "react";
import { Wind, Activity, CalendarDays, TrendingUp } from "lucide-react";

import StatCard from "../components/StatCard";
import AirQualityChart from "../components/AirQualityChart";
import DataStatus from "../components/DataStatus";
import {
  getApiErrorMessage,
  getForecast,
  getSensorSummary,
  type ForecastResponse,
  type SensorSummary,
} from "../services/api";
import ErrorMessage from "../components/ErrorMessage";
import { sensorTypeLabel } from "../utils/sensorDetails";

function getSensorFreshness(timestamp: string) {
  const ageHours =
    (Date.now() - new Date(timestamp).getTime()) / (1000 * 60 * 60);

  if (ageHours <= 6) {
    return { label: "Fresh", className: "fresh" };
  }

  if (ageHours <= 12) {
    return { label: "Delayed", className: "delayed" };
  }

  return { label: "Stale", className: "stale" };
}

const Overview = () => {
  const [sensorSummary, setSensorSummary] = useState<SensorSummary | null>(null);
  const [forecast, setForecast] = useState<ForecastResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forecastLoading, setForecastLoading] = useState(true);
  const [forecastError, setForecastError] = useState<string | null>(null);

  const loadSensorSummary = useCallback(() => {
    setLoading(true);
    setError(null);

    getSensorSummary()
      .then(setSensorSummary)
      .catch((err) => {
        console.error("Sensor summary API error:", err);
        setError(getApiErrorMessage(err));
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    loadSensorSummary();
  }, [loadSensorSummary]);

  const loadForecast = useCallback(() => {
    setForecastLoading(true);
    setForecastError(null);

    getForecast()
      .then(setForecast)
      .catch((err) => {
        console.error("Forecast API error:", err);
        setForecastError(getApiErrorMessage(err));
      })
      .finally(() => {
        setForecastLoading(false);
      });
  }, []);

  useEffect(() => {
    loadForecast();
  }, [loadForecast]);

  if (loading) {
    return <div className="overview">Loading dashboard statistics...</div>;
  }

  if (error) {
    return (
      <div className="overview">
        <ErrorMessage message={error} onRetry={loadSensorSummary} />
      </div>
    );
  }

  if (!sensorSummary) {
    return <div className="overview">No dashboard data available.</div>;
  }

  return (
    <div className="overview">
      <div className="sensor-source-label">
        <span>Live sensor data</span>
        <strong>{sensorSummary.station}</strong>
        <small>
          Source: {sensorSummary.data_source} · Sensor ID:{" "}
          {sensorSummary.sensor_id}
          {sensorTypeLabel(sensorSummary) && ` · ${sensorTypeLabel(sensorSummary)}`}
        </small>
      </div>

      <DataStatus />

      <div className="stats-grid">
        <StatCard
          title="Latest PM2.5"
          value={sensorSummary.current_pm25.toFixed(2)}
          unit="µg/m³"
          icon={Wind}
          description={`Latest sensor reading · ${sensorSummary.latest_age_hours.toFixed(1)} hours ago`}
        />

        <StatCard
          title="24-Hour Average"
          value={sensorSummary.average_24h.toFixed(2)}
          unit="µg/m³"
          icon={Activity}
          description={`${sensorSummary.hours_reported_24h} of 24 hours reported`}
        />

        <StatCard
          title="7-Day Average"
          value={sensorSummary.average_7d.toFixed(2)}
          unit="µg/m³"
          icon={CalendarDays}
          description={`${sensorSummary.hours_reported_7d} of 168 hours reported`}
        />

        <StatCard
          title="7-Day Peak"
          value={sensorSummary.peak_7d.toFixed(2)}
          unit="µg/m³"
          icon={TrendingUp}
          description={`Peak recorded · ${new Date(sensorSummary.peak_7d_time).toLocaleString()}`}
        />
      </div>

      <section className="forecast-section">
        <div className="section-header">
          <div>
            <h2>AI Air Quality Forecast</h2>
            <p>
              {forecast?.station ?? "Learning Alliance Intl. DHA"} ·
              Experimental ML predictions
            </p>
          </div>

          <button onClick={loadForecast} disabled={forecastLoading}>
            {forecastLoading ? "Updating..." : "Refresh Forecast"}
          </button>
        </div>

        {forecastLoading && <p>Loading air quality forecast...</p>}

        {forecastError && (
          <ErrorMessage message={forecastError} onRetry={loadForecast} />
        )}

        {forecast && !forecastLoading && !forecastError && (
          <>
            <div className="forecast-current">
              <span>Latest PM2.5 reading</span>
              <strong>
                {forecast.current_pm25.toFixed(2)} {forecast.unit}
              </strong>
              <small>
                Updated: {new Date(forecast.latest_reading).toLocaleString()}
              </small>

              {/* A div, not a span: ".forecast-current span" would override the badge colours */}
              {(() => {
                const freshness = getSensorFreshness(forecast.latest_reading);
                return (
                  <div
                    className={`sensor-status sensor-status-${freshness.className}`}
                  >
                    {freshness.label}
                  </div>
                );
              })()}
            </div>

            <div className="forecast-grid">
              {forecast.horizons.map((horizon) => (
                <div
                  key={horizon.horizon_hours}
                  className={
                    horizon.available
                      ? "forecast-card"
                      : "forecast-card forecast-card-unavailable"
                  }
                >
                  <span>In {horizon.horizon_hours} hours</span>

                  {horizon.available && horizon.pm25 !== null ? (
                    <>
                      <strong>{horizon.pm25.toFixed(2)}</strong>
                      <small>
                        µg/m³ ·{" "}
                        {new Date(horizon.forecast_time).toLocaleString()}
                      </small>
                    </>
                  ) : (
                    <>
                      <strong>Unavailable</strong>
                      <small>{horizon.reason}</small>
                    </>
                  )}
                </div>
              ))}
            </div>
          </>
        )}

        <p className="forecast-disclaimer">
          Experimental ML forecasts based on one monitoring sensor (
          {forecast?.station ?? "Learning Alliance Intl. DHA"}). Predictions are
          not citywide measurements or official health advisories. On held-out
          data the 24-hour forecast was only slightly more accurate than
          assuming tomorrow equals today; longer horizons are hidden because
          they did not outperform the persistence baseline on held-out test
          data. Expect errors of tens of µg/m³. After very polluted hours (150
          µg/m³ or more) the forecast tends to overestimate the next day and is
          no better than assuming tomorrow equals today.
        </p>
      </section>

      <AirQualityChart />
    </div>
  );
};

export default Overview;
