import { useCallback, useEffect, useState } from "react";
import StationTable from "../components/StationTable";
import {
  getApiErrorMessage,
  getOpenAQStations,
  type OpenAQStationsResponse,
  type ReadingStatus,
} from "../services/api";
import ErrorMessage from "../components/ErrorMessage";

type StatusFilter = "All" | ReadingStatus;
type SortOrder = "none" | "high" | "low";

const stationsPerPage = 3;

const Monitoring = () => {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<StatusFilter>("All");
  const [sortOrder, setSortOrder] = useState<SortOrder>("none");
  const [currentPage, setCurrentPage] = useState(1);
  const [data, setData] = useState<OpenAQStationsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const stations = data?.stations ?? [];

  const filteredStations = stations
    .filter((station) => {
      const matchesSearch = `${station.name} ${station.neighbourhood} ${station.source_name ?? ""}`
        .toLowerCase()
        .includes(search.toLowerCase());

      const matchesStatus = status === "All" || station.status === status;

      return matchesSearch && matchesStatus;
    })
    .sort((a, b) => {
      if (sortOrder === "none") return 0;
      // Stations without a reading always go last
      if (a.pm25 === null) return 1;
      if (b.pm25 === null) return -1;
      return sortOrder === "high" ? b.pm25 - a.pm25 : a.pm25 - b.pm25;
    });

  const totalPages = Math.max(Math.ceil(filteredStations.length / stationsPerPage), 1);

  // A filter can shrink the list below the current page; never show an empty page
  const page = Math.min(currentPage, totalPages);
  const startIndex = (page - 1) * stationsPerPage;

  const paginatedStations = filteredStations.slice(
    startIndex,
    startIndex + stationsPerPage,
  );

  const loadStations = useCallback(() => {
    setLoading(true);
    setError(null);

    getOpenAQStations()
      .then(setData)
      .catch((err) => {
        console.error("OpenAQ stations API error:", err);
        setError(getApiErrorMessage(err));
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    loadStations();
  }, [loadStations]);

  if (loading) {
    return <div className="monitoring-page">Loading stations...</div>;
  }

  if (error || !data) {
    return (
      <div className="monitoring-page">
        <ErrorMessage
          message={error ?? "No station data available."}
          onRetry={loadStations}
        />
      </div>
    );
  }

  return (
    <div className="monitoring-page">
      <h2>Live Monitoring Stations</h2>
      <p>
        Latest PM2.5 readings from {data.data_source} sensors. Search, filter
        and sort monitoring stations.
      </p>

      <div className="station-summary">
        <div>
          <h3>{stations.length}</h3>
          <p>Total Stations</p>
        </div>

        <div>
          <h3>{data.counts.live}</h3>
          <p>Live Readings</p>
        </div>

        <div>
          <h3>{data.counts.stale + data.counts.unavailable}</h3>
          <p>Stale or Unavailable</p>
        </div>
      </div>

      <div className="monitoring-controls">
        <input
          type="text"
          className="station-search"
          placeholder="Search stations..."
          aria-label="Search stations"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />

        <select
          className="station-select"
          aria-label="Filter by reading status"
          value={status}
          onChange={(event) => setStatus(event.target.value as StatusFilter)}
        >
          <option value="All">All Stations</option>
          <option value="live">Live</option>
          <option value="stale">Stale</option>
          <option value="unavailable">Unavailable</option>
        </select>

        <select
          className="station-select"
          aria-label="Sort by PM2.5"
          value={sortOrder}
          onChange={(event) => setSortOrder(event.target.value as SortOrder)}
        >
          <option value="none">Default Order</option>
          <option value="high">Highest PM2.5</option>
          <option value="low">Lowest PM2.5</option>
        </select>
      </div>

      <StationTable stations={paginatedStations} />

      <div className="pagination">
        <button
          disabled={page === 1}
          onClick={() => setCurrentPage(page - 1)}
        >
          Previous
        </button>

        <span>
          Page {page} of {totalPages}
        </span>

        <button
          disabled={page >= totalPages}
          onClick={() => setCurrentPage(page + 1)}
        >
          Next
        </button>
      </div>

      <div className="severity-legend">
        <span className="legend-item">
          <span className="legend-dot good-dot" />
          Good
        </span>

        <span className="legend-item">
          <span className="legend-dot moderate-dot" />
          Moderate
        </span>

        <span className="legend-item">
          <span className="legend-dot unhealthy-dot" />
          Unhealthy
        </span>

        <span className="legend-item">
          <span className="legend-dot hazardous-dot" />
          Hazardous
        </span>
      </div>

      <p className="history-source-note">
        Source: {data.data_source}, fetched at{" "}
        {new Date(data.fetched_at).toLocaleTimeString()}. Readings older than{" "}
        {data.stale_after_hours} hours are marked stale and shown without a
        severity colour. Each station uses the nearest OpenAQ sensor; Gulberg
        uses CERP Office and Walled City uses Civil Secretariat as proxies. All
        are low-cost sensors (AirGradient or Hawanama/AirVisual), not
        reference-grade monitors, and the two networks can read differently.
      </p>
    </div>
  );
};

export default Monitoring;
