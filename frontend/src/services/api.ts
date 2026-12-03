import axios from "axios";

import type { SensorDetails } from "../utils/sensorDetails";

const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL,
  timeout: 10000,
});

// Centralized API response error handling
api.interceptors.response.use(
  (response) => response,
  (error) => {
    console.error("API Error:", error.response?.data || error.message);

    return Promise.reject(error);
  }
);

// Convert API errors into user-friendly messages
export function getApiErrorMessage(error: unknown): string {
  if (!axios.isAxiosError(error)) {
    return "Something went wrong. Please try again.";
  }

  // Request timeout
  if (
    error.code === "ECONNABORTED" ||
    error.code === "ETIMEDOUT"
  ) {
    return "The server took too long to respond. Please try again.";
  }

  // Backend unavailable or network error
  if (!error.response) {
    return "Can't reach the server. Make sure the backend is running.";
  }

  // Get error detail from FastAPI
  const detail = (error.response.data as { detail?: unknown })?.detail;

  if (typeof detail === "string" && detail) {
    return detail;
  }

  // Handle HTTP status codes
  switch (error.response.status) {
    case 400:
      return "Invalid request. Please check your input.";

    case 404:
      return "The requested resource was not found.";

    case 500:
      return "Internal server error. Please try again later.";

    case 503:
      return "The service is temporarily unavailable.";

    default:
      return `Request failed (${error.response.status}). Please try again.`;
  }
}


export interface ForecastHorizon {
  horizon_hours: number;
  forecast_time: string;
  available: boolean;
  pm25: number | null; // null when the horizon is unavailable
  reason: string | null;
  model: string;
  test_mae: number | null;
  test_improvement_over_persistence_pct: number | null;
}

export interface ForecastResponse extends SensorDetails {
  station: string;
  sensor_id: number;
  location_id: number;
  latest_reading: string;
  current_pm25: number;
  unit: string;
  forecasts: {
    "24h": number | null;
    "48h": number | null;
    "72h": number | null;
  };
  horizons: ForecastHorizon[];
  data_source: string;
  model: string;
  model_version: string;
}

export async function getForecast(): Promise<ForecastResponse> {
  const response = await api.get<ForecastResponse>("/api/forecast");
  return response.data;
}

export interface DailyReading {
  date: string;
  label: string;
  pm25: number | null; // null when the sensor reported nothing that day
  hours: number;
}

export interface DailyReadingsResponse extends SensorDetails {
  station: string;
  sensor_id: number;
  unit: string;
  data_source: string;
  timezone: string;
  latest_reading: string;
  days: DailyReading[];
}

export async function getDailyReadings(days = 7): Promise<DailyReadingsResponse> {
  const response = await api.get<DailyReadingsResponse>("/api/readings/daily", {
    params: { days },
  });
  return response.data;
}

export interface SensorSummary extends SensorDetails {
  station: string;
  sensor_id: number;
  unit: string;
  data_source: string;
  latest_reading: string;
  latest_age_hours: number;
  current_pm25: number;
  average_24h: number;
  hours_reported_24h: number;
  peak_7d: number;
  peak_7d_time: string;
  average_7d: number;
  hours_reported_7d: number;
}

export async function getSensorSummary(): Promise<SensorSummary> {
  const response = await api.get<SensorSummary>("/api/sensor-summary");
  return response.data;
}

export type ReadingStatus = "live" | "stale" | "unavailable";

export interface OpenAQStation extends SensorDetails {
  id: number;
  name: string;
  neighbourhood: string;
  lat: number;
  lng: number;
  sensor_id: number | null;
  source_name: string | null;
  pm25: number | null; // null when unavailable
  measured_at: string | null; // when the sensor measured it (UTC)
  age_hours: number | null;
  status: ReadingStatus;
  error: string | null;
}

export interface OpenAQStationsResponse {
  data_source: string;
  fetched_at: string;
  cache_ttl_seconds: number;
  stale_after_hours: number;
  counts: Record<ReadingStatus, number>;
  stations: OpenAQStation[];
}

export async function getOpenAQStations(): Promise<OpenAQStationsResponse> {
  const response = await api.get<OpenAQStationsResponse>("/api/openaq/stations");
  return response.data;
}

export type HistoryRange = "weekly" | "monthly" | "yearly";

export interface HistoryPoint {
  label: string;
  start: string; // local date (YYYY-MM-DD) the day or month starts
  pm25: number | null; // null when the sensor reported nothing
  max: number | null;
  min: number | null;
  hours: number; // hourly readings behind this point
  expected_hours: number;
}

export interface ReadingsHistoryResponse {
  data_source: string;
  station: SensorDetails & {
    id: number;
    name: string;
    neighbourhood: string;
    sensor_id: number | null;
    source_name: string | null;
  };
  range: HistoryRange;
  bucket: "day" | "month";
  timezone: string;
  points: HistoryPoint[];
  stats: {
    average: number | null;
    max: number | null;
    min: number | null;
    hours: number;
  };
  first_reading: string | null;
  last_reading: string | null;
}

export interface ReadingsStation extends SensorDetails {
  id: number;
  name: string;
  source_name: string | null;
  readings: number;
  first_reading: string | null;
  last_reading: string | null;
}

export async function getReadingsHistory(
  range: HistoryRange,
  stationId: number,
): Promise<ReadingsHistoryResponse> {
  const response = await api.get<ReadingsHistoryResponse>(
    `/api/readings/history/${range}`,
    { params: { station_id: stationId } },
  );
  return response.data;
}

export async function getReadingsStations(): Promise<ReadingsStation[]> {
  const response = await api.get<{ stations: ReadingsStation[] }>(
    "/api/readings/stations",
  );
  return response.data.stations;
}


export type DataFreshness = "fresh" | "delayed" | "stale" | "no_data";

export interface SensorDataStatus {
  station_id: number;
  sensor_id: number;
  name: string;
  used_by_forecast: boolean;
  latest_reading: string | null; // null when nothing is stored
  age_hours: number | null;
  status: DataFreshness;
  missing_hours: { "24h": number; "7d": number };
}

export interface DataStatusResponse {
  checked_at: string;
  overall: "ok" | "degraded" | "stale";
  thresholds_hours: { fresh: number; stale_after: number };
  collector: {
    last_new_reading_stored_at: string | null;
    hours_since_last_new_reading: number | null;
  };
  sensors: SensorDataStatus[];
}

export async function getDataStatus(): Promise<DataStatusResponse> {
  const response = await api.get<DataStatusResponse>("/api/status");
  return response.data;
}


export interface AssistantSource {
  label: string;
  as_of: string | null;
}

export interface AssistantAnswer {
  question: string;
  answer: string;
  method: "local_model" | "template";
  note: string | null;
  model: string;
  sources: AssistantSource[];
  disclaimer: string;
  facts_gathered_at: string;
}

// The local model can take a while, especially on its first question
export async function askAssistant(question: string): Promise<AssistantAnswer> {
  const response = await api.post<AssistantAnswer>(
    "/api/assistant",
    { question },
    { timeout: 120000 },
  );
  return response.data;
}

export default api;
