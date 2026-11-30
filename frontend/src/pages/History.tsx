import { useCallback, useEffect, useState } from "react";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from "recharts";

import {
  getApiErrorMessage,
  getReadingsHistory,
  getReadingsStations,
  type HistoryPoint,
  type HistoryRange,
  type ReadingsHistoryResponse,
  type ReadingsStation,
} from "../services/api";
import ErrorMessage from "../components/ErrorMessage";
import { sensorTypeLabel } from "../utils/sensorDetails";

const DEFAULT_STATION_ID = 2; // Learning Alliance (DHA): long, reliable record

// A point based on less than this share of its hours is marked partial
const PARTIAL_COVERAGE = 0.75;

const RANGE_DESCRIPTIONS: Record<HistoryRange, string> = {
  weekly: "Last 7 days · daily averages",
  monthly: "Last 30 days · daily averages",
  yearly: "Last 12 months · monthly averages",
};

function isPartial(point: HistoryPoint) {
  return point.hours > 0 && point.hours < point.expected_hours * PARTIAL_COVERAGE;
}

function formatValue(value: number | null) {
  return value === null ? "—" : value.toFixed(1);
}

const History = () => {
  const [range, setRange] = useState<HistoryRange>("weekly");
  const [stationId, setStationId] = useState(DEFAULT_STATION_ID);
  const [stations, setStations] = useState<ReadingsStation[]>([]);
  const [data, setData] = useState<ReadingsHistoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getReadingsStations()
      .then(setStations)
      .catch((err) => console.error("Readings stations API error:", err));
  }, []);

  const loadHistory = useCallback(() => {
    setLoading(true);
    setError(null);

    getReadingsHistory(range, stationId)
      .then(setData)
      .catch((err) => {
        console.error("History API error:", err);
        setError(getApiErrorMessage(err));
      })
      .finally(() => {
        setLoading(false);
      });
  }, [range, stationId]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  const points = data?.points ?? [];
  const partialPoints = points.filter(isPartial);
  const missingPoints = points.filter((point) => point.hours === 0);

  const exportCSV = () => {
    if (!data) return;

    const csvContent = [
      ["Period", "Start date", "Average PM2.5 (µg/m³)", "Max", "Min",
        "Hours with readings", "Expected hours"],
      ...points.map((point) => [
        point.label,
        point.start,
        point.pm25 ?? "",
        point.max ?? "",
        point.min ?? "",
        point.hours,
        point.expected_hours,
      ]),
    ]
      .map((row) => row.map((cell) => `"${cell}"`).join(","))
      .join("\n");

    const blob = new Blob([csvContent], {
      type: "text/csv;charset=utf-8;",
    });

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;
    link.download = `pm25-${data.station.name.toLowerCase().replace(/\s+/g, "-")}-${range}.csv`;
    link.click();

    URL.revokeObjectURL(url);
  };

  return (
    <div className="history-page">
      <h2>Historical Air Quality</h2>
      <p>
        Real hourly PM2.5 measurements from {data?.data_source ?? "OpenAQ"},
        averaged by day or month in Lahore time.
      </p>

      <div className="history-controls">
        <label htmlFor="history-station">Station:</label>

        <select
          id="history-station"
          value={stationId}
          onChange={(event) => setStationId(Number(event.target.value))}
        >
          {stations.length === 0 && (
            <option value={DEFAULT_STATION_ID}>Loading stations...</option>
          )}
          {stations.map((station) => (
            <option key={station.id} value={station.id}>
              {station.name}
              {station.source_name ? ` (${station.source_name})` : ""}
            </option>
          ))}
        </select>

        <label htmlFor="history-range">Time range:</label>

        <select
          id="history-range"
          value={range}
          onChange={(event) => setRange(event.target.value as HistoryRange)}
        >
          <option value="weekly">Weekly</option>
          <option value="monthly">Monthly</option>
          <option value="yearly">Yearly</option>
        </select>
      </div>

      {loading && <p>Loading historical data...</p>}

      {error && <ErrorMessage message={error} onRetry={loadHistory} />}

      {data && !loading && !error && (
        <>
          <button className="export-button" onClick={exportCSV}>
            Export CSV
          </button>

          <div className="history-stats">
            <div className="history-stat-card">
              <h3>Average PM2.5</h3>
              <strong>{formatValue(data.stats.average)}</strong>
              <span>µg/m³</span>
            </div>

            <div className="history-stat-card">
              <h3>Highest hourly PM2.5</h3>
              <strong>{formatValue(data.stats.max)}</strong>
              <span>µg/m³</span>
            </div>

            <div className="history-stat-card">
              <h3>Lowest hourly PM2.5</h3>
              <strong>{formatValue(data.stats.min)}</strong>
              <span>µg/m³</span>
            </div>
          </div>

          <div className="history-chart-card">
            <h3>
              {range.charAt(0).toUpperCase() + range.slice(1)} PM2.5 Trend ·{" "}
              {data.station.name}
            </h3>
            <p>
              {RANGE_DESCRIPTIONS[range]} · based on {data.stats.hours} hourly
              readings
            </p>

            <ResponsiveContainer width="100%" height={350}>
              <LineChart data={points}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="label" />
                <YAxis />
                <Tooltip
                  formatter={(value) => [`${value} µg/m³`, "Average PM2.5"]}
                  labelFormatter={(label, payload) => {
                    const point = payload?.[0]?.payload as HistoryPoint | undefined;
                    return point
                      ? `${label} (${point.hours} of ${point.expected_hours} hours)`
                      : label;
                  }}
                />
                <Line
                  type="monotone"
                  dataKey="pm25"
                  stroke="#2563eb"
                  strokeWidth={3}
                  connectNulls={false}
                />
              </LineChart>
            </ResponsiveContainer>

            {(partialPoints.length > 0 || missingPoints.length > 0) && (
              <p className="history-coverage-note">
                {missingPoints.length > 0 &&
                  `No readings: ${missingPoints.map((p) => p.label).join(", ")}. `}
                {partialPoints.length > 0 &&
                  `Partial data (under ${PARTIAL_COVERAGE * 100}% of hours): ${partialPoints
                    .map((p) => p.label)
                    .join(", ")}.`}
              </p>
            )}
          </div>

          <div className="history-table-card">
            <h3>Historical Readings</h3>

            <table className="history-table">
              <thead>
                <tr>
                  <th>Period</th>
                  <th>Average PM2.5 (µg/m³)</th>
                  <th>Max</th>
                  <th>Min</th>
                  <th>Hours with readings</th>
                </tr>
              </thead>

              <tbody>
                {points.map((point) => (
                  <tr key={point.start}>
                    <td>{point.label}</td>
                    <td>{formatValue(point.pm25)}</td>
                    <td>{formatValue(point.max)}</td>
                    <td>{formatValue(point.min)}</td>
                    <td>
                      {point.hours} / {point.expected_hours}
                      {isPartial(point) && " (partial)"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="history-source-note">
            Source: {data.data_source} · {data.station.source_name ?? "no sensor mapped"}
            {data.station.sensor_id ? ` (sensor ${data.station.sensor_id})` : ""}
            {data.first_reading &&
              ` · Stored readings from ${new Date(data.first_reading).toLocaleDateString()}`}
            {data.last_reading &&
              ` to ${new Date(data.last_reading).toLocaleString()}`}
            .{sensorTypeLabel(data.station) && ` ${sensorTypeLabel(data.station)}.`} One
            monitoring sensor, not a citywide average.
          </p>
        </>
      )}
    </div>
  );
};

export default History;
