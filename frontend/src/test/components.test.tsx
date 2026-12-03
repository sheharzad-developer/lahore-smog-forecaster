import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ErrorMessage from "../components/ErrorMessage";
import DataStatus from "../components/DataStatus";
import Assistant from "../pages/Assistant";
import Overview from "../pages/Overview";
import * as api from "../services/api";
import type { AssistantAnswer, DataStatusResponse, ForecastResponse, SensorSummary } from "../services/api";

vi.mock("../services/api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../services/api")>();
  return {
    ...original,
    getDataStatus: vi.fn(),
    getForecast: vi.fn(),
    getSensorSummary: vi.fn(),
    askAssistant: vi.fn(),
  };
});

// Recharts needs a real layout engine; the chart has its own page and is not under test here
vi.mock("../components/AirQualityChart", () => ({ default: () => null }));

const mocked = vi.mocked(api);

function networkError() {
  return Object.assign(new Error("Network Error"), { isAxiosError: true, code: "ERR_NETWORK" });
}

function status(overall: DataStatusResponse["overall"], sensorStatus: "fresh" | "stale" | "no_data"): DataStatusResponse {
  return {
    checked_at: "2026-12-03T10:00:00+00:00",
    overall,
    thresholds_hours: { fresh: 6, stale_after: 12 },
    collector: { last_new_reading_stored_at: null, hours_since_last_new_reading: 0.5 },
    sensors: [
      {
        station_id: 2,
        sensor_id: 13154528,
        name: "Learning Alliance Intl. DHA",
        used_by_forecast: true,
        latest_reading: sensorStatus === "no_data" ? null : "2026-12-03T07:00:00+00:00",
        age_hours: sensorStatus === "no_data" ? null : sensorStatus === "fresh" ? 3 : 30,
        status: sensorStatus,
        missing_hours: { "24h": 0, "7d": 1 },
      },
    ],
  };
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("ErrorMessage", () => {
  it("shows the message and calls retry", () => {
    const onRetry = vi.fn();
    render(<ErrorMessage message="Can't reach the server." onRetry={onRetry} />);

    expect(screen.getByRole("alert").textContent).toContain("Can't reach the server.");
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});

describe("DataStatus", () => {
  it("shows a loading state, then current sensors", async () => {
    mocked.getDataStatus.mockResolvedValue(status("ok", "fresh"));
    render(<DataStatus />);

    expect(screen.getByText("Checking data freshness...")).toBeTruthy();
    expect(await screen.findByText("All 1 sensors are current")).toBeTruthy();
    expect(screen.getByText(/1 missing hour in 7 days/)).toBeTruthy();
  });

  it("never presents stale data as current", async () => {
    mocked.getDataStatus.mockResolvedValue(status("stale", "stale"));
    render(<DataStatus />);

    expect(await screen.findByText(/No sensor has current data/)).toBeTruthy();
    expect(screen.getByText("Stale")).toBeTruthy();
  });

  it("says when nothing is stored", async () => {
    mocked.getDataStatus.mockResolvedValue(status("stale", "no_data"));
    render(<DataStatus />);

    expect(await screen.findByText(/No readings stored/)).toBeTruthy();
    expect(screen.getByText("No data")).toBeTruthy();
  });

  it("shows an error with a working retry", async () => {
    mocked.getDataStatus.mockRejectedValueOnce(networkError()).mockResolvedValueOnce(status("ok", "fresh"));
    render(<DataStatus />);

    expect((await screen.findByRole("alert")).textContent).toContain("Data status unavailable");
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("All 1 sensors are current")).toBeTruthy();
  });
});

const SUMMARY: SensorSummary = {
  station: "Learning Alliance Intl. DHA",
  sensor_id: 13154528,
  unit: "µg/m³",
  data_source: "OpenAQ",
  latest_reading: new Date().toISOString(),
  latest_age_hours: 2.5,
  current_pm25: 280,
  average_24h: 277,
  hours_reported_24h: 24,
  peak_7d: 355,
  peak_7d_time: "2026-12-02T05:00:00+00:00",
  average_7d: 209.6,
  hours_reported_7d: 168,
};

const UNAVAILABLE = "Did not beat the persistence baseline on held-out test data, so no forecast is shown for this horizon.";

const FORECAST: ForecastResponse = {
  station: "Learning Alliance Intl. DHA",
  sensor_id: 13154528,
  location_id: 4527173,
  latest_reading: new Date().toISOString(),
  current_pm25: 280,
  unit: "µg/m³",
  forecasts: { "24h": 277.18, "48h": null, "72h": null },
  horizons: [24, 48, 72].map((hours) => ({
    horizon_hours: hours,
    forecast_time: "2026-12-04T07:00:00+00:00",
    available: hours === 24,
    pm25: hours === 24 ? 277.18 : null,
    reason: hours === 24 ? null : UNAVAILABLE,
    model: "random_forest",
    test_mae: 38.32,
    test_improvement_over_persistence_pct: 2.3,
  })),
  data_source: "OpenAQ",
  model: "HistGradientBoosting / RandomForest (per horizon)",
  model_version: "v2",
};

describe("Overview", () => {
  it("shows the 24h forecast and marks 48h and 72h unavailable without a number", async () => {
    mocked.getSensorSummary.mockResolvedValue(SUMMARY);
    mocked.getForecast.mockResolvedValue(FORECAST);
    mocked.getDataStatus.mockResolvedValue(status("ok", "fresh"));
    render(<Overview />);

    expect(await screen.findByText("277.18")).toBeTruthy();
    expect(screen.getAllByText("Unavailable")).toHaveLength(2);
    expect(screen.getAllByText(UNAVAILABLE)).toHaveLength(2);
  });

  it("shows the forecast error with retry when the forecast is withheld", async () => {
    mocked.getSensorSummary.mockResolvedValue(SUMMARY);
    mocked.getDataStatus.mockResolvedValue(status("ok", "fresh"));
    mocked.getForecast.mockRejectedValue(
      Object.assign(new Error("503"), {
        isAxiosError: true,
        response: { status: 503, data: { detail: "Forecast unavailable: Latest data is 9.0 hours old." } },
      }),
    );
    render(<Overview />);

    expect(await screen.findByText("Forecast unavailable: Latest data is 9.0 hours old.")).toBeTruthy();
    expect(screen.queryByText("277.18")).toBeNull();
  });

  it("shows an error page with retry when the backend is down", async () => {
    mocked.getSensorSummary.mockRejectedValue(networkError());
    mocked.getForecast.mockRejectedValue(networkError());
    mocked.getDataStatus.mockRejectedValue(networkError());
    render(<Overview />);

    expect((await screen.findAllByRole("alert"))[0].textContent).toContain("Can't reach the server");
    expect(screen.getAllByRole("button", { name: /retry/i }).length).toBeGreaterThan(0);
  });
});

const ANSWER: AssistantAnswer = {
  question: "Which monitored station has the highest reading?",
  answer: "Gulberg III has the highest reading: 568.0 µg/m³, measured 2026-12-03 12:00 Lahore time.",
  method: "local_model",
  note: null,
  model: "llama3.2",
  sources: [{ label: "Sensor readings (OpenAQ, stored hourly)", as_of: "2026-12-03 12:00 Lahore time" }],
  disclaimer: "Informational only. Not medical or public-health advice; follow official advisories.",
  facts_gathered_at: "2026-12-03 15:00 Lahore time",
};

describe("Assistant", () => {
  const renderPage = () => render(<MemoryRouter><Assistant /></MemoryRouter>);

  it("answers a suggested question with sources and the disclaimer", async () => {
    mocked.askAssistant.mockResolvedValue(ANSWER);
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: ANSWER.question }));
    expect(screen.getByRole("status").textContent).toContain(ANSWER.question);

    expect(await screen.findByText(ANSWER.answer)).toBeTruthy();
    expect(screen.getByText(/Checked against the data/)).toBeTruthy();
    expect(screen.getByText(/newest 2026-12-03 12:00 Lahore time/)).toBeTruthy();
    expect(screen.getByText(ANSWER.disclaimer)).toBeTruthy();
  });

  it("labels answers given directly from the data", async () => {
    mocked.askAssistant.mockResolvedValue({
      ...ANSWER,
      method: "template",
      note: "Answered directly from the data because Ollama is not running.",
    });
    renderPage();

    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "highest?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("Answered directly from the data")).toBeTruthy();
    expect(screen.getByText(/Ollama is not running/)).toBeTruthy();
  });

  it("shows an error with retry when the backend can't be reached", async () => {
    mocked.askAssistant.mockRejectedValueOnce(networkError()).mockResolvedValueOnce(ANSWER);
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: ANSWER.question }));
    expect((await screen.findByRole("alert")).textContent).toContain("Can't reach the server");

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText(ANSWER.answer)).toBeTruthy();
  });

  it("does not send an empty question", () => {
    renderPage();
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
    expect(mocked.askAssistant).not.toHaveBeenCalled();
  });
});
