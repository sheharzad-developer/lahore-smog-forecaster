import type { OpenAQStation } from "../services/api";
import { sensorTypeLabel } from "../utils/sensorDetails";

interface StationTableProps {
  stations: OpenAQStation[];
}

const STATUS_LABELS = {
  live: "Live",
  stale: "Stale",
  unavailable: "Unavailable",
} as const;

function severityClass(pm25: number) {
  if (pm25 <= 15) return "good";
  if (pm25 <= 35) return "moderate";
  if (pm25 <= 55) return "unhealthy";
  return "hazardous";
}

function formatAge(hours: number) {
  return hours < 48 ? `${hours.toFixed(1)} h ago` : `${(hours / 24).toFixed(1)} days ago`;
}

const StationTable = ({ stations }: StationTableProps) => {
  return (
    <div className="table-container">
      <table className="station-table">
        <thead>
          <tr>
            <th>Station</th>
            <th>Neighbourhood</th>
            <th>PM2.5 (µg/m³)</th>
            <th>Last measured</th>
            <th>Status</th>
          </tr>
        </thead>

        <tbody>
          {stations.map((station) => (
            <tr key={station.id}>
              <td>
                {station.name}
                {station.source_name && (
                  <small className="station-source">{station.source_name}</small>
                )}
                {sensorTypeLabel(station) && (
                  <small className="station-source">{sensorTypeLabel(station)}</small>
                )}
              </td>
              <td>{station.neighbourhood}</td>
              <td>
                {station.pm25 === null ? (
                  "—"
                ) : (
                  <span
                    className={`pm25-badge ${
                      // Only a live reading gets a severity colour
                      station.status === "live" ? severityClass(station.pm25) : "old"
                    }`}
                  >
                    {station.pm25} µg/m³
                  </span>
                )}
              </td>
              <td>
                {station.measured_at && station.age_hours !== null
                  ? `${new Date(station.measured_at).toLocaleString()} (${formatAge(station.age_hours)})`
                  : "—"}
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

      {stations.length === 0 && (
        <p className="table-empty">No monitoring stations found.</p>
      )}
    </div>
  );
};

export default StationTable;
