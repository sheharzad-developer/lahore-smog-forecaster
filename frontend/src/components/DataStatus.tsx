import { useCallback, useEffect, useState } from "react";

import ErrorMessage from "./ErrorMessage";
import {
  getApiErrorMessage,
  getDataStatus,
  type DataFreshness,
  type DataStatusResponse,
} from "../services/api";

const LABELS: Record<DataFreshness, string> = {
  fresh: "Fresh",
  delayed: "Delayed",
  stale: "Stale",
  no_data: "No data",
};

// "No data" uses the stale colours: both mean nothing current to show
const badgeClass = (status: DataFreshness) =>
  `sensor-status sensor-status-${status === "no_data" ? "stale" : status}`;

function formatAge(hours: number | null): string {
  if (hours === null) return "never";
  if (hours < 1) return `${Math.round(hours * 60)} min ago`;
  return `${hours.toFixed(1)} h ago`;
}

function summary(data: DataStatusResponse): string {
  const total = data.sensors.length;
  const fresh = data.sensors.filter((s) => s.status === "fresh").length;
  if (data.overall === "ok") return `All ${total} sensors are current`;
  if (data.overall === "degraded") return `${fresh} of ${total} sensors are current`;
  return "No sensor has current data: the hourly collector may not be running";
}

/** How current the stored readings are, per sensor, and when the collector last stored one. */
const DataStatus = () => {
  const [data, setData] = useState<DataStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // State is only set when the request finishes, never synchronously in the effect
  const fetchStatus = useCallback(
    () =>
      getDataStatus()
        .then((result) => {
          setData(result);
          setError(null);
        })
        .catch((err) => setError(getApiErrorMessage(err)))
        .finally(() => setLoading(false)),
    [],
  );

  useEffect(() => {
    fetchStatus();
  }, [fetchStatus]);

  const retry = () => {
    setLoading(true);
    setError(null);
    fetchStatus();
  };

  if (loading && !data) {
    return <div className="data-status">Checking data freshness...</div>;
  }

  if (error) {
    return <ErrorMessage message={`Data status unavailable: ${error}`} onRetry={retry} />;
  }

  if (!data) return null;

  const overallBadge: DataFreshness =
    data.overall === "ok" ? "fresh" : data.overall === "degraded" ? "delayed" : "stale";

  return (
    <section className="data-status" aria-label="Data freshness">
      <div className="data-status-header">
        <span className={badgeClass(overallBadge)}>{summary(data)}</span>
        <small>
          Collector last stored a new reading{" "}
          {formatAge(data.collector.hours_since_last_new_reading)} · Fresh means
          the newest reading is at most {data.thresholds_hours.fresh} h old
          (OpenAQ publishes readings 1–3 h late)
        </small>
      </div>

      <ul className="data-status-sensors">
        {data.sensors.map((sensor) => (
          <li key={sensor.sensor_id}>
            <strong>
              {sensor.name}
              {sensor.used_by_forecast && <em> · forecast</em>}
            </strong>
            <span className={badgeClass(sensor.status)}>{LABELS[sensor.status]}</span>
            <small>
              {sensor.latest_reading
                ? `Newest reading ${formatAge(sensor.age_hours)}`
                : "No readings stored"}
              {sensor.missing_hours["7d"] > 0 &&
                ` · ${sensor.missing_hours["7d"]} missing ${sensor.missing_hours["7d"] === 1 ? "hour" : "hours"} in 7 days`}
            </small>
          </li>
        ))}
      </ul>
    </section>
  );
};

export default DataStatus;
