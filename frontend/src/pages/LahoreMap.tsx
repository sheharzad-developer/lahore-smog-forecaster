import {
  MapContainer,
  TileLayer,
  CircleMarker,
  Popup,
  Pane,
} from "react-leaflet";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  getApiErrorMessage,
  getOpenAQStations,
  type OpenAQStation,
  type OpenAQStationsResponse,
  type ReadingStatus,
} from "../services/api";
import ErrorMessage from "../components/ErrorMessage";
import { sensorTypeLabel } from "../utils/sensorDetails";

import "leaflet/dist/leaflet.css";

type StatusFilter = "All" | "Live" | "Stale" | "Unavailable";

// The backend caches OpenAQ for 10 minutes, so refreshing every minute
// does not multiply OpenAQ requests.
const REFRESH_INTERVAL_MS = 60_000;

// Leaflet's default popup offset is [0, 7]. At the default zoom, the
// Johar Town popup then covered the nearby Model Town marker by 21 px, so
// clicks on Model Town hit the popup instead. Lifting popups 27 px clears
// it; autoClose (one popup at a time) then closes Johar Town and opens
// Model Town as expected.
const POPUP_OFFSET: [number, number] = [0, -20];

// Above Leaflet's popupPane (700) and below its controls (800)
const MARKER_PANE_Z_INDEX = 750;

const STATUS_LABELS: Record<ReadingStatus, string> = {
  live: "Live",
  stale: "Stale",
  unavailable: "Unavailable",
};

// Only these values appear in the URL; anything else means "All"
function parseStatusFilter(value: string | null): StatusFilter {
  return value === "Live" || value === "Stale" || value === "Unavailable"
    ? value
    : "All";
}

// Same thresholds as the legend and the air quality badge
function pm25Colour(pm25: number): string {
  if (pm25 <= 15) return "#16a34a";
  if (pm25 <= 35) return "#d97706";
  if (pm25 <= 55) return "#ea580c";
  return "#dc2626";
}

// Live readings are coloured by PM2.5. Old or missing readings are grey
// with a dashed outline, so they can't be mistaken for current values.
function markerStyle(station: OpenAQStation) {
  if (station.status === "live" && station.pm25 !== null) {
    return {
      color: "#ffffff",
      fillColor: pm25Colour(station.pm25),
      fillOpacity: 0.85,
      weight: 2,
    };
  }
  if (station.status === "stale") {
    return {
      color: "#374151",
      fillColor: "#9ca3af",
      fillOpacity: 0.6,
      weight: 2,
      dashArray: "4 4",
    };
  }
  return {
    color: "#6b7280",
    fillColor: "#ffffff",
    fillOpacity: 0.3,
    weight: 2,
    dashArray: "2 4",
  };
}

function formatAge(hours: number): string {
  return hours < 48
    ? `${hours.toFixed(1)} hours ago`
    : `${(hours / 24).toFixed(1)} days ago`;
}

const LahoreMap = () => {
  const [data, setData] = useState<OpenAQStationsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const statusFilter = parseStatusFilter(searchParams.get("status"));

  const setStatusFilter = (value: StatusFilter) => {
    setSearchParams(value === "All" ? {} : { status: value }, {
      replace: true,
    });
  };

  const stations = data?.stations ?? [];

  // Only live readings count towards current air quality
  const liveStations = stations.filter(
    (station): station is OpenAQStation & { pm25: number } =>
      station.status === "live" && station.pm25 !== null,
  );

  const averagePM25 =
    liveStations.length > 0
      ? liveStations.reduce((sum, station) => sum + station.pm25, 0) /
        liveStations.length
      : 0;

  const highestStation = liveStations.reduce<
    (typeof liveStations)[number] | null
  >(
    (highest, station) =>
      !highest || station.pm25 > highest.pm25 ? station : highest,
    null,
  );

  // With no live stations there is no current average, so don't claim "Good"
  const airQuality =
    liveStations.length === 0
      ? { label: "No data", className: "no-data" }
      : averagePM25 <= 15
        ? { label: "Good", className: "good" }
        : averagePM25 <= 35
          ? { label: "Moderate", className: "moderate" }
          : averagePM25 <= 55
            ? { label: "Unhealthy", className: "unhealthy" }
            : { label: "High PM2.5", className: "high" };

  const filteredStations =
    statusFilter === "All"
      ? stations
      : stations.filter(
          (station) => STATUS_LABELS[station.status] === statusFilter,
        );

  // background = true for the automatic refresh: keep the map on screen
  // (no loading screen, so zoom/pan and open popups survive) and keep the
  // last good data if a refresh fails, instead of showing the error screen.
  const loadStations = useCallback((background = false) => {
    if (!background) {
      setLoading(true);
      setError(null);
    }

    getOpenAQStations()
      .then((response) => {
        setData(response);
        setRefreshError(null);
      })
      .catch((err) => {
        console.error("OpenAQ stations API error:", err);
        if (background) {
          setRefreshError(getApiErrorMessage(err));
        } else {
          setError(getApiErrorMessage(err));
        }
      })
      .finally(() => {
        if (!background) {
          setLoading(false);
        }
      });
  }, []);

  useEffect(() => {
    loadStations();

    const intervalId = window.setInterval(() => {
      loadStations(true);
    }, REFRESH_INTERVAL_MS);

    return () => {
      window.clearInterval(intervalId);
    };
  }, [loadStations]);

  if (loading) {
    return <div className="map-page">Loading map stations...</div>;
  }

  if (error || !data) {
    return (
      <div className="map-page">
        <ErrorMessage
          message={error ?? "No station data available."}
          onRetry={() => loadStations()}
        />
      </div>
    );
  }

  return (
    <div className="map-page">
      <h2>Lahore Air Quality Map</h2>
      <p>
        Latest PM2.5 readings from {data.data_source} sensors near each station.
        Readings older than {data.stale_after_hours} hours are marked stale.
      </p>

      <div className="map-summary">
        <div className="summary-card">
          <h3>Average PM2.5 (live)</h3>
          <p>
            {liveStations.length > 0
              ? `${averagePM25.toFixed(1)} µg/m³`
              : "No live readings"}
          </p>
        </div>

        <div className="summary-card">
          <h3>Air Quality</h3>
          <p className={`air-quality-badge ${airQuality.className}`}>
            {airQuality.label}
          </p>
        </div>

        <div className="summary-card">
          <h3>Live Stations</h3>
          <p>
            {data.counts.live} / {stations.length}
          </p>
        </div>

        <div className="summary-card">
          <h3>Highest Live Reading</h3>
          <p>
            {highestStation
              ? `${highestStation.name} (${highestStation.pm25} µg/m³)`
              : "No live readings"}
          </p>
        </div>
      </div>

      <div className="map-filter">
        <select
          className="station-select"
          aria-label="Filter map by reading status"
          value={statusFilter}
          onChange={(event) =>
            setStatusFilter(event.target.value as StatusFilter)
          }
        >
          <option value="All">All stations</option>
          <option value="Live">Live only</option>
          <option value="Stale">Stale only</option>
          <option value="Unavailable">Unavailable only</option>
        </select>

        <span>
          Showing {filteredStations.length} of {stations.length} stations ·{" "}
          {data.counts.live} live, {data.counts.stale} stale,{" "}
          {data.counts.unavailable} unavailable · Fetched from OpenAQ at{" "}
          {new Date(data.fetched_at).toLocaleTimeString()}
        </span>

        {refreshError && (
          <span className="map-refresh-error">
            Couldn't refresh ({refreshError}). Showing the last loaded data.
          </span>
        )}
      </div>

      <div className="map-container">
        <MapContainer
          center={[31.5204, 74.3587]}
          zoom={11}
          scrollWheelZoom={true}
          style={{ height: "100%", width: "100%" }}
        >
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />

          {/* Markers sit above the popup layer (Leaflet's popupPane is z-index 700),
              so an open popup can never block clicks on another station. */}
          <Pane name="station-markers" style={{ zIndex: MARKER_PANE_Z_INDEX }}>
            {filteredStations.map((station) => (
              <CircleMarker
                key={station.id}
                center={[station.lat, station.lng]}
                radius={10}
                pathOptions={markerStyle(station)}
              >
                <Popup offset={POPUP_OFFSET} autoClose>
                  <strong>{station.name}</strong>
                  <br />
                  Source: {data.data_source} ·{" "}
                  {station.source_name ?? "no sensor mapped"}
                  <br />
                  {sensorTypeLabel(station) && (
                    <>
                      {sensorTypeLabel(station)}
                      <br />
                    </>
                  )}
                  PM2.5:{" "}
                  {station.pm25 !== null
                    ? `${station.pm25} µg/m³`
                    : "No reading"}
                  <br />
                  {station.measured_at && station.age_hours !== null && (
                    <>
                      Measured: {new Date(station.measured_at).toLocaleString()}{" "}
                      ({formatAge(station.age_hours)})
                      <br />
                    </>
                  )}
                  Status: <strong>{STATUS_LABELS[station.status]}</strong>
                  {station.status === "stale" && (
                    <>
                      <br />
                      Old reading, not current air quality.
                    </>
                  )}
                  {station.error && (
                    <>
                      <br />
                      {station.error}
                    </>
                  )}
                </Popup>
              </CircleMarker>
            ))}
          </Pane>
        </MapContainer>
      </div>

      <div className="station-readings">
        <h3>Station readings</h3>

        <div className="station-readings-scroll">
          <table>
            <thead>
              <tr>
                <th>Station</th>
                <th>PM2.5</th>
                <th>Last measured</th>
                <th>Reading age</th>
                <th>Data source</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {filteredStations.map((station) => (
                <tr key={station.id}>
                  <td>{station.name}</td>
                  <td>
                    {station.pm25 !== null ? `${station.pm25} µg/m³` : "—"}
                  </td>
                  <td>
                    {station.measured_at
                      ? new Date(station.measured_at).toLocaleString()
                      : "—"}
                  </td>
                  <td>
                    {station.age_hours !== null
                      ? formatAge(station.age_hours)
                      : "—"}
                  </td>
                  <td>
                    {data.data_source} ·{" "}
                    {station.source_name ?? "no sensor mapped"}
                    {sensorTypeLabel(station) && (
                      <small className="station-source">
                        {sensorTypeLabel(station)}
                      </small>
                    )}
                  </td>
                  <td>
                    <span
                      className={`reading-status reading-status-${station.status}`}
                      title={station.error ?? undefined}
                    >
                      {STATUS_LABELS[station.status]}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="map-legend">
        <h3>Map Legend</h3>

        <div className="map-legend-items">
          <span>
            <i className="legend-color green" /> Good
          </span>
          <span>
            <i className="legend-color amber" /> Moderate
          </span>
          <span>
            <i className="legend-color orange" /> Unhealthy
          </span>
          <span>
            <i className="legend-color red" /> High PM2.5
          </span>
          <span>
            <i className="legend-color stale" /> Stale (over{" "}
            {data.stale_after_hours}h old)
          </span>
          <span>
            <i className="legend-color unavailable" /> Unavailable
          </span>
        </div>
      </div>
    </div>
  );
};

export default LahoreMap;
