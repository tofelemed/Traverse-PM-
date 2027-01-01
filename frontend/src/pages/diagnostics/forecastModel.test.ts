import { describe, expect, it } from "vitest";

import type { Forecast } from "../../api/forecasts";
import type { Alert, SensorNow } from "../../api/types";
import {
  defaultTarget,
  fitValue,
  forecastAlertId,
  forecastLine,
  intervalText,
  openingForecast,
  statedForecast,
  urgencyText,
} from "./forecastModel";

const SENSORS = [
  { tag_id: 11, contribution: 0.2 },
  { tag_id: 12, contribution: 0.6 }, // the top contributor
  { tag_id: 13, contribution: 0 },
] as SensorNow[];
const DI_ALERT = { id: 1, model_id: 5, kind: "di", tag_id: null } as Alert;
const SENSOR_ALERT = { id: 7, model_id: 5, kind: "sensor", tag_id: 11 } as Alert;
const LAST_DI = { target: "di", tag_id: null } as Forecast;

describe("which alert a forecast sets the urgency of (PHI-001 §12)", () => {
  it("is the alert's own forecast only", () => {
    expect(forecastAlertId(DI_ALERT, 5, "di", SENSORS)).toBe(1);
    expect(forecastAlertId(DI_ALERT, 5, "12", SENSORS)).toBe(1); // the most important sensor
    expect(forecastAlertId(DI_ALERT, 5, "11", SENSORS)).toBeNull(); // exploring another
    expect(forecastAlertId(SENSOR_ALERT, 5, "11", SENSORS)).toBe(7);
    expect(forecastAlertId(SENSOR_ALERT, 5, "di", SENSORS)).toBeNull();
    expect(forecastAlertId(DI_ALERT, 6, "di", SENSORS)).toBeNull(); // another model's alert
    expect(forecastAlertId(undefined, 5, "di", SENSORS)).toBeNull();
  });

  it("starts on the sensor of a sensor alert, even after a DI forecast", () => {
    expect(defaultTarget(SENSORS, SENSOR_ALERT, LAST_DI)).toBe("11");
    expect(defaultTarget(SENSORS, DI_ALERT, LAST_DI)).toBe("di");
    expect(defaultTarget(SENSORS, DI_ALERT, undefined)).toBe("12");
  });

  it("opens on a stored forecast of the target its settings open on", () => {
    const onDi = { ...LAST_DI, id: 2, alert_id: null } as Forecast;
    const onSensor = { target: "corrected", tag_id: 11, id: 1, alert_id: null } as Forecast;
    expect(openingForecast([onDi, onSensor], SENSOR_ALERT)).toBe(onSensor);
    expect(openingForecast([onDi], SENSOR_ALERT)).toBeUndefined();
    expect(openingForecast([onDi, onSensor], DI_ALERT)).toBe(onDi);
  });

  it("states a crossing under an hour away plainly", () => {
    expect(intervalText(0, 0.4)).toBe("under 1 h");
    expect(intervalText(0, 0)).toBe("limit passed"); // the value is beyond it now
    expect(intervalText(5.2, 5.4)).toBe("about 5 h");
    expect(intervalText(6, 30)).toBe("6–30 h");
  });
});

describe("the forecast a page states", () => {
  const now = Date.parse("2027-01-01T12:00:00Z");
  const f = (extra: Partial<Forecast>) =>
    ({
      id: 1,
      alert_id: null,
      target: "di",
      tag_id: null,
      threshold_kind: "alert",
      threshold: 30,
      created_at: "2027-01-01T11:00:00Z",
      valid: true,
      urgency: "High",
      lower_h: 96,
      median_h: 150,
      upper_h: 216,
      ...extra,
    }) as Forecast;
  const alert = { ...DI_ALERT, severity: "Alert" } as Alert;

  it("is the alert's own, and never the model's limit once it is passed", () => {
    const trial = f({ id: 3, target: "corrected", tag_id: 12, threshold_kind: "custom" });
    const own = f({ id: 1, alert_id: 1 });
    const alarm = f({ id: 2, alert_id: 1, target: "corrected", threshold_kind: "alarm" });
    expect(statedForecast([trial, own], { ...alert, severity: "Warning" }, now)).toBe(own);
    expect(statedForecast([trial, own], alert, now)).toBeUndefined();
    expect(statedForecast([trial, own, alarm], alert, now)).toBe(alarm);
  });

  it("without an alert is a recent one of the DI against its alert limit", () => {
    expect(
      statedForecast([f({ threshold_kind: "custom" }), f({ id: 2 })], undefined, now)?.id,
    ).toBe(2);
    expect(
      statedForecast([f({ created_at: "2026-12-25T00:00:00Z" })], undefined, now),
    ).toBeUndefined();
  });

  it("names the limit it is about", () => {
    const alarm = f({ target: "corrected", threshold_kind: "alarm", threshold: 95 });
    expect(forecastLine(alarm, "°C")).toBe("High, 4–9 d to alarm 95.0 °C");
    expect(forecastLine(f({ valid: false }))).toBe("No trend towards alert limit 30.0 %");
    expect(forecastLine(f({ lower_h: 0, median_h: 0, upper_h: 0 }))).toBe(
      "Alert limit 30.0 % already passed",
    );
  });
});

describe("the forecast curve and its wording", () => {
  it("is flat until the change, then grows", () => {
    const params = { level: 20, size: 30, age_days: 3, rate: 1 };
    const fit = { method: "linear", params, r2: 0.9 } as Forecast["fit"];
    expect(fitValue(fit, -5)).toBe(20);
    expect(fitValue(fit, 0)).toBe(50);
    expect(fitValue(fit, 3)).toBeCloseTo(80);
    const levelling = {
      ...fit,
      method: "levelling",
      params: { ...params, rate: -5 },
    } as typeof fit;
    expect(fitValue(levelling, 30)).toBeLessThan(50.3);
  });

  it("still draws forecasts stored before the change was located", () => {
    const old = { method: "exponential", params: { c: 1, a: 2, b: 0 }, r2: 0.9 } as Forecast["fit"];
    expect(fitValue(old, 4)).toBe(3);
  });

  it("gives the earliest time when the limit is more likely not reached", () => {
    expect(urgencyText("High", 60, null, null)).toBe("High, 2.5 d at the earliest");
    expect(urgencyText("Low", null, null, null)).toBe("Low, not reached within 30 d");
    expect(urgencyText("High", 60, 120, 90)).toBe("High, 2–5 d");
  });
});
