import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { Forecast } from "../../api/forecasts";
import type { Alert, ModelDetail, SensorNow } from "../../api/types";
import { ADMIN, ALERTS, fakeApi } from "../../test/fakeApi";
import { ME_KEY } from "../../app/queryClient";
import { ChartGroup } from "../../components/ChartGroup";
import { ForecastTab } from "./AnalysisPage";

const MODEL = { id: 1, in_service: { version: 1 } } as unknown as ModelDetail;
const SENSOR = {
  tag_id: 99,
  source_name: "K101.TI1016.PV",
  description: "Thrust pad temperature",
  unit: "°C",
} as SensorNow;
const OTHER = { ...SENSOR, tag_id: 98, source_name: "K101.PI1002.PV", unit: "barg" };
const DI_ALERT = ALERTS[0] as unknown as Alert;
const SENSOR_ALERT = { ...ALERTS[1], kind: "sensor", tag_id: 99 } as unknown as Alert;

const NO_TREND = {
  id: 5,
  model_id: 1,
  target: "di",
  tag_id: null,
  tag: null,
  threshold_kind: "alert",
  threshold: 25,
  direction: "up",
  window_days: 7,
  at: "2026-10-21T10:00:00Z",
  fit: { method: null, params: {}, r2: null },
  points: 0,
  valid: false,
  reason: "No trend to threshold",
  median_h: null,
  lower_h: null,
  upper_h: null,
  crossing_at: null,
  urgency: "None",
  summary: "No trend to threshold",
  reference_basis: null,
  reference_value: null,
  series: [],
  alert_id: null,
  created_at: "2026-10-21T10:00:00Z",
  created_by: null,
  onset_at: null,
  version_id: 1,
};

function signedIn(user = ADMIN) {
  const client = new QueryClient();
  client.setQueryData(ME_KEY, user);
  return client;
}

function renderTab(alert: Alert, sensors: SensorNow[] = [SENSOR, OTHER]) {
  const { calls } = fakeApi({
    "POST /forecasts": () => ({ status: 422, body: { title: "Too few points" } }),
  });
  render(
    <QueryClientProvider client={signedIn()}>
      <MemoryRouter>
        <ForecastTab model={MODEL} sensors={sensors} alert={alert} last={undefined} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup() };
}

const sent = (calls: { method: string; path: string; body: unknown }[]) =>
  calls.find((c) => c.method === "POST" && c.path === "/forecasts")!.body as Record<
    string,
    unknown
  >;

describe("time-to-threshold forecast settings", () => {
  it("sends a sensor limit with its direction", async () => {
    const { calls, user } = renderTab(SENSOR_ALERT);
    await user.selectOptions(screen.getByLabelText("Target"), "99");
    await user.selectOptions(screen.getByLabelText("Limit type"), "down");
    await user.type(screen.getByLabelText("Limit (°C)"), "40");
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(sent(calls)).toMatchObject({
      target: "corrected",
      tag_id: 99,
      threshold_kind: "custom",
      threshold: 40,
      direction: "down",
      alert_id: SENSOR_ALERT.id, // the alert is on this sensor
    });
  });

  it("stores the most important sensor's forecast with the DI alert (PHI-001 §12)", async () => {
    const { calls, user } = renderTab(DI_ALERT, [
      { ...SENSOR, contribution: 0.2 },
      { ...OTHER, contribution: 0.7 },
    ]);
    await user.type(screen.getByLabelText("Limit (barg)"), "12");
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(sent(calls)).toMatchObject({ tag_id: 98, direction: "up", alert_id: DI_ALERT.id });
  });

  it("keeps an exploratory forecast away from the alert's urgency", async () => {
    const { calls, user } = renderTab(DI_ALERT, [
      { ...SENSOR, contribution: 0.7 },
      { ...OTHER, contribution: 0.2 },
    ]);
    await user.selectOptions(screen.getByLabelText("Target"), "98");
    await user.type(screen.getByLabelText("Limit (barg)"), "12");
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(sent(calls)).toMatchObject({ tag_id: 98, alert_id: null });
  });

  it("opens on a sensor alert's own sensor", () => {
    renderTab(SENSOR_ALERT);
    expect(screen.getByLabelText<HTMLSelectElement>("Target").value).toBe("99");
  });

  it("opens on the sensor contributing most, else the DI", () => {
    renderTab(DI_ALERT, [
      { ...SENSOR, contribution: 0.2 },
      { ...OTHER, contribution: 0.7 },
    ]);
    expect(screen.getByLabelText<HTMLSelectElement>("Target").value).toBe("98");
  });

  it("takes the tag's alarm limit and the chosen reference load", async () => {
    const { calls, user } = renderTab(DI_ALERT, [{ ...SENSOR, alarm_hi: 95, contribution: 1 }]);
    expect(screen.getByLabelText("Limit")).toHaveDisplayValue("Alarm 95 °C");
    await user.selectOptions(screen.getByLabelText("Reference load"), "p90");
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(sent(calls)).toMatchObject({
      target: "corrected",
      tag_id: 99,
      threshold_kind: "alarm",
      threshold: null,
      direction: "up",
      reference: "p90",
    });
  });

  it("offers the tag's trip limit, or another value", async () => {
    const { calls, user } = renderTab(DI_ALERT, [
      { ...SENSOR, alarm_hi: 95, trip_hi: 110, contribution: 1 },
    ]);
    const limit = screen.getByLabelText("Limit");
    await user.selectOptions(limit, "Trip 110 °C");
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(sent(calls)).toMatchObject({ threshold_kind: "trip", threshold: null });

    await user.selectOptions(limit, "Other value");
    expect(screen.getByRole("button", { name: /run/i })).toBeDisabled();
    await user.type(screen.getByLabelText("Value (°C)"), "120");
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(calls.filter((c) => c.method === "POST").at(-1)?.body).toMatchObject({
      threshold_kind: "custom",
      threshold: 120,
    });
  });

  it("stores a DI forecast with the DI alert", async () => {
    const { calls, user } = renderTab(DI_ALERT);
    await user.click(screen.getByRole("button", { name: /run/i }));
    expect(sent(calls)).toMatchObject({
      target: "di",
      threshold_kind: "alert",
      direction: null,
      alert_id: DI_ALERT.id,
    });
  });
});

describe("the picture of a forecast", () => {
  it("shows the projection up to the crossing, also where the page's period ends now", async () => {
    const at = Date.parse("2026-10-21T10:00:00Z");
    const hour = (n: number) => new Date(at + n * 3_600_000).toISOString();
    const forecast = {
      ...NO_TREND,
      at: hour(0),
      fit: { method: "linear", params: { a: 15, b: 2 }, r2: 0.9 },
      points: 48,
      valid: true,
      reason: null,
      median_h: 120,
      lower_h: 100,
      upper_h: 140,
      crossing_at: hour(120),
      urgency: "High",
      series: Array.from({ length: 48 }, (_, i) => ({ ts: hour(i - 47), value: 11 + i / 12 })),
    };
    fakeApi({ "GET /forecasts/5": () => ({ status: 200, body: forecast }) });
    render(
      <QueryClientProvider client={signedIn()}>
        <MemoryRouter>
          <ChartGroup from={at - 7 * 86_400_000} to={at}>
            <ForecastTab
              model={MODEL}
              sensors={[SENSOR]}
              alert={DI_ALERT}
              last={forecast as unknown as Forecast}
            />
          </ChartGroup>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const chart = await screen.findByRole("slider", { name: /^Forecast/ });
    expect(Number(chart.getAttribute("aria-valuemax"))).toBeGreaterThan(at + 140 * 3_600_000);
  });
});

describe("a forecast on screen is re-run each scoring cycle (PHI-001 §12.3)", () => {
  it("asks again with the same settings a cycle later", async () => {
    const { calls } = fakeApi({ "POST /forecasts": () => ({ status: 201, body: NO_TREND }) });
    render(
      <QueryClientProvider client={signedIn()}>
        <MemoryRouter>
          <ForecastTab model={MODEL} sensors={[SENSOR]} alert={DI_ALERT} last={undefined} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.selectOptions(screen.getByLabelText("Target"), "di");
      await user.click(screen.getByRole("button", { name: /run/i }));
      await vi.waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1));
      await vi.advanceTimersByTimeAsync(60_000);
      const posts = calls.filter((c) => c.method === "POST");
      expect(posts).toHaveLength(2);
      expect(posts[1]!.body).toEqual(posts[0]!.body);
    } finally {
      vi.useRealTimers();
    }
  });
});
