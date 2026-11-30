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

import ErrorMessage from "./ErrorMessage";
import {
  getApiErrorMessage,
  getDailyReadings,
  type DailyReading,
  type DailyReadingsResponse,
} from "../services/api";

// A day with fewer readings than this is labelled as partial
const FULL_DAY_HOURS = 20;

const AirQualityChart = () => {
  const [data, setData] = useState<DailyReadingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadReadings = useCallback(() => {
    setLoading(true);
    setError(null);

    getDailyReadings(7)
      .then(setData)
      .catch((err) => {
        console.error("Daily readings API error:", err);
        setError(getApiErrorMessage(err));
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    loadReadings();
  }, [loadReadings]);

  const partialDays =
    data?.days.filter((day) => day.hours > 0 && day.hours < FULL_DAY_HOURS) ?? [];

  return (
    <div className="chart-card">
      <h2>PM2.5 Historical Trend</h2>
      <p>
        {data
          ? `Daily average · ${data.station} · last 7 days (${data.data_source} sensor readings)`
          : "Daily average · last 7 days"}
      </p>

      {loading && <p>Loading recent readings...</p>}

      {error && <ErrorMessage message={error} onRetry={loadReadings} />}

      {data && !loading && !error && (
        <>
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={data.days}>
              <CartesianGrid strokeDasharray="3 3" />

              <XAxis dataKey="label" />

              <YAxis
                label={{
                  value: "PM2.5 (µg/m³)",
                  angle: -90,
                  position: "insideLeft",
                }}
              />

              <Tooltip
                formatter={(value) => [`${value} µg/m³`, "Daily average"]}
                labelFormatter={(label, payload) => {
                  const day = payload?.[0]?.payload as DailyReading | undefined;
                  return day ? `${label} (${day.hours} of 24 hours)` : label;
                }}
              />

              <Line
                type="monotone"
                dataKey="pm25"
                stroke="#2563eb"
                strokeWidth={3}
                dot={{ r: 5 }}
                connectNulls={false}
              />
            </LineChart>
          </ResponsiveContainer>

          <small className="chart-note">
            Latest reading: {new Date(data.latest_reading).toLocaleString()}
            {partialDays.length > 0 &&
              ` · Partial days: ${partialDays
                .map((day) => `${day.label} (${day.hours}h)`)
                .join(", ")}`}
          </small>
        </>
      )}
    </div>
  );
};

export default AirQualityChart;
