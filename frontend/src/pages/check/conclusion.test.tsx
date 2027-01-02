import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { CaseSummary } from "../../api/cases";
import type { Diagnosis, LikelyCause } from "../../api/diagnostics";
import type { User } from "../../api/auth";
import type { Forecast } from "../../api/forecasts";
import type { Alert, ModelDetail, ModelSummary } from "../../api/types";
import { ADMIN, ALERTS, fakeApi } from "../../test/fakeApi";
import { NO_DETAILS } from "../../app/work";
import { Conclusion } from "./Conclusion";

const ALERT = ALERTS[0] as unknown as Alert;
const CAUSE: LikelyCause = {
  mode_id: 4,
  name: "Bearing wear",
  confirmed: true,
  not_measured: [],
  explains_largest: true,
};

function show(
  diagnosis: Pick<Diagnosis, "cause" | "largest">,
  props: Partial<ComponentProps<typeof Conclusion>> = {},
  permissions: User["permissions"] = { alert_actions: "yes", manage_cases: "yes", models: "yes" },
) {
  const { calls } = fakeApi({
    "GET /auth/me": () => ({
      status: 200,
      body: { user: { ...ADMIN, permissions }, csrf_token: "c" },
    }),
    "GET /roles": () => ({
      status: 200,
      body: [
        {
          code: "de_vibration",
          name: "Drive-end vibration",
          quantity: "vibration velocity",
          unit: "mm/s",
          description: "",
          retired: false,
          types: [],
        },
      ],
    }),
    "GET /models/1/diagnostics": () => ({
      status: 200,
      body: {
        model_id: 1,
        asset_code: "K-101",
        asset_type: "centrifugal_compressor",
        version_id: 1,
        at: "2026-10-21T08:15:00Z",
        modes: [
          {
            mode: {
              id: 4,
              asset_type: "centrifugal_compressor",
              code: "bearing_wear",
              name: "Bearing wear",
              version: 1,
              iso_code: null,
              description: "",
              symptoms: [],
              tasks: [{ ...NO_DETAILS, description: "Inspect the bearing" }],
              comment: "",
              updated_at: "2026-10-01T00:00:00Z",
              updated_by: null,
              retired_at: null,
            },
            score: 82,
            supported: true,
            insufficient_evidence: false,
            explained: 1,
            evaluated_weight: 1,
            total_weight: 1,
            symptoms: [],
            trend: [],
          },
        ],
        ...diagnosis,
      },
    }),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Conclusion
          model={{ id: 1, in_service: { version: 1 } } as unknown as ModelDetail}
          loading={false}
          health={10}
          band="Alert"
          alert={ALERT}
          others={0}
          alertsUrl="/alerts?scope=K-101"
          openCase={undefined}
          forecast={undefined}
          facts={null}
          {...props}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return () => calls.filter((c) => c.path !== "/auth/me");
}

describe("the likely cause (one rule for every page)", () => {
  it("names a confirmed cause with its tasks", async () => {
    show({ cause: CAUSE, largest: null });
    expect(await screen.findByText("Bearing wear")).toBeVisible();
    expect(screen.getByText("Inspect the bearing")).toBeVisible();
    expect(screen.getByText("No forecast to a plant limit")).toBeVisible();
  });

  it("names every cause the readings fit equally well", async () => {
    show({ cause: { ...CAUSE, equally_likely: ["Shaft misalignment"] }, largest: null });
    expect(await screen.findByText("Bearing wear or shaft misalignment")).toBeVisible();
  });

  it("judges nothing while the equipment is stopped, and says since when", async () => {
    const calls = show(
      { cause: null, largest: null },
      { band: "Not running", health: null, alert: undefined, stoppedAt: "2026-07-01T06:00:00Z" },
    );
    expect(await screen.findByText("Not running")).toBeVisible();
    expect(screen.getByText(/^Since 01 Jul 06:00/)).toBeVisible();
    expect(screen.getAllByText("Not assessed while stopped")).toHaveLength(2);
    expect(calls()).toHaveLength(0);
  });

  it("names none without a clear symptom, and says what deviates most", async () => {
    show({ cause: null, largest: { tag_id: 9, source_name: "K101.TI1016.PV", z: 7 } });
    expect(await screen.findByText("No clear match")).toBeVisible();
    expect(screen.getByText("Largest deviation: TI-1016")).toBeVisible();
    expect(screen.queryByText("Inspect the bearing")).not.toBeInTheDocument();
  });

  it("says when a cause is not confirmed, and when it leaves the largest deviation open", async () => {
    show({
      cause: {
        ...CAUSE,
        confirmed: false,
        not_measured: ["de_vibration", "axial_displacement", "lube_oil_pressure"],
        explains_largest: false,
      },
      largest: { tag_id: 9, source_name: "K101.TI1016.PV", z: 7 },
    });
    expect(await screen.findByText("Possibly bearing wear")).toBeVisible();
    expect(
      await screen.findByText(
        "Not confirmed: Drive-end vibration, axial displacement not measured",
      ),
    ).toBeVisible();
    expect(screen.getByText("Does not explain the largest deviation, TI-1016")).toBeVisible();
  });

  it("diagnoses an alert that returned to normal at the moment it was raised", async () => {
    const calls = show(
      { cause: CAUSE, largest: null },
      { alert: { ...ALERT, condition_active: false, state: "RTN-Unacknowledged" }, others: 2 },
    );
    expect(await screen.findByText("Likely cause when raised")).toBeVisible();
    expect(calls()[0]!.query.get("at")).toBe(ALERT.raised_at);
    expect(screen.getByRole("link", { name: "2 more open" })).toHaveAttribute(
      "href",
      "/alerts?scope=K-101",
    );
  });

  it("asks nobody to acknowledge a warning", async () => {
    show(
      { cause: null, largest: null },
      { band: "Watch", alert: { ...ALERT, id: 53, severity: "Warning" } },
    );
    expect(await screen.findByRole("link", { name: "Warning A-53" })).toBeVisible();
    expect(screen.getByText(/closes by itself, raised/)).toBeVisible();
    expect(screen.queryByText(/unacknowledged/)).not.toBeInTheDocument();
  });
});

describe("limits beside the model", () => {
  const SETTLING = {
    id: 1,
    in_service: { version: 1 },
    runtime: { settling_until: "2026-07-01T14:00:00Z" },
  } as unknown as ModelDetail;

  it("says until when a started machine settles, and judges nothing before", async () => {
    const calls = show(
      { cause: CAUSE, largest: null },
      { model: SETTLING, band: "Unknown", health: null, alert: undefined },
    );
    expect(await screen.findByText("Settling until 01 Jul 14:00")).toBeVisible();
    expect(screen.getAllByText("Not assessed while settling")).toHaveLength(2);
    expect(screen.getByText("Nothing needed")).toBeVisible();
    expect(calls()).toHaveLength(0);
  });

  it("gives the limit as the reason of an alert, without the cause of an older cycle", async () => {
    const calls = show(
      { cause: CAUSE, largest: null },
      {
        model: SETTLING,
        health: null,
        alert: {
          ...ALERT,
          kind: "sensor",
          tag: "K101.VI1012.PV",
          conditions: [{ source: "zone", severity: "Alert", text: "Zone D, above 7.1 mm/s" }],
        },
        vibration: [
          {
            tag_id: 9,
            source_name: "K101.VI1012.PV",
            description: "",
            unit: "mm/s",
            actual: 8,
            zone: "D",
          },
        ],
      },
    );
    expect(await screen.findByText("VI-1012 zone D, above 7.1 mm/s")).toBeVisible();
    expect(screen.getByText("Settling until 01 Jul 14:00")).toBeVisible();
    expect(screen.queryByText(/^Vibration zone/)).not.toBeInTheDocument();
    expect(screen.getByText("Check the readings")).toBeVisible();
    expect(calls()).toHaveLength(0);
  });

  it("names the reading in the worst vibration zone", async () => {
    const reading = (source_name: string, zone: string | null) => ({
      tag_id: 1,
      source_name,
      description: "",
      unit: "mm/s",
      actual: 1,
      zone,
    });
    show(
      { cause: null, largest: null },
      {
        band: "Healthy",
        health: 96,
        alert: undefined,
        vibration: [
          reading("K101.VI1.PV", "A/B"),
          reading("K101.VI2.PV", "B"),
          reading("K101.TI3.PV", null),
        ],
      },
    );
    expect(await screen.findByText("Vibration zone B, VI-2")).toBeVisible();
  });
});

describe("an alert held during a planned outage", () => {
  it("is explained by its own moment, and nothing presses", async () => {
    const forecast = {
      valid: true,
      at: new Date().toISOString(),
      lower_h: 2,
      median_h: 5,
      upper_h: 9,
    } as unknown as Forecast;
    const held = { ...ALERT, held_until: "2026-10-25T06:00:00Z" };
    const calls = show(
      { cause: CAUSE, largest: null },
      { band: "Not running", health: null, alert: held, forecast },
    );
    expect(await screen.findByText("Likely cause when raised")).toBeVisible();
    expect(calls()[0]!.query.get("at")).toBe(ALERT.raised_at);
    expect(screen.getByText(/held during the outage/)).toBeVisible();
    expect(screen.getByText("Not assessed while stopped")).toBeVisible();
    expect(screen.queryByText(/^Act /)).not.toBeInTheDocument();
    expect(await screen.findByText("Check it during the outage")).toBeVisible();
    expect(screen.getByText("Inspect the bearing")).toBeVisible();
  });
});

describe("the time to the limit", () => {
  const hoursAgo = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
  const forecast = (age: number) =>
    ({
      valid: true,
      target: "di",
      threshold_kind: "alert",
      threshold: 25,
      at: hoursAgo(age),
      lower_h: 97,
      median_h: 120,
      upper_h: 143,
      fit: { method: "linear", params: {}, r2: 0.9 },
    }) as unknown as Forecast;

  it("counts from now, and says when the forecast is an old one", async () => {
    show({ cause: null, largest: null }, { forecast: forecast(48) });
    expect(await screen.findByText(/2–4\sd to alert limit/)).toBeVisible();
    expect(screen.getByText(/^Forecast of /)).toBeVisible();
  });

  it("names the alert the limit belongs to, and the last day to act of its case", async () => {
    const limitCase = {
      id: 6,
      number: "C-0006",
      status: "New",
      act_by: "2099-01-08",
      lead_days: 4,
      due: null,
    } as unknown as CaseSummary;
    show(
      { cause: null, largest: null },
      { forecast: forecast(1), limitAlert: { ...ALERT, id: 49 }, limitCase },
    );
    expect(await screen.findByRole("link", { name: "alert A-49" })).toHaveAttribute(
      "href",
      "/alerts?alert=49",
    );
    expect(screen.getByText("Act by 8 Jan")).toBeVisible();
  });

  it("does not take the date of the shown alert's case for the limit of another", async () => {
    const openCase = {
      id: 7,
      number: "C-0007",
      status: "New",
      act_by: "2099-01-08",
      lead_days: 4,
      due: null,
    } as unknown as CaseSummary;
    show(
      { cause: null, largest: null },
      { forecast: forecast(1), limitAlert: { ...ALERT, id: 49 }, openCase },
    );
    expect(await screen.findByRole("link", { name: "alert A-49" })).toBeVisible();
    expect(screen.queryByText("Act by 8 Jan")).not.toBeInTheDocument();
  });

  it("states none while the machine stands, also with an alert in force", async () => {
    show(
      { cause: null, largest: null },
      { band: "Not running", health: null, forecast: forecast(1) },
    );
    expect(await screen.findByText("Not assessed while stopped")).toBeVisible();
    expect(screen.queryByText(/alert limit/)).not.toBeInTheDocument();
  });
});

describe("what to do", () => {
  it("names a case that is for another alert, and does not take it as the answer", async () => {
    const otherCase = { id: 9, number: "C-0009", status: "New" } as unknown as CaseSummary;
    show({ cause: CAUSE, largest: null }, { otherCase });
    expect(await screen.findByText("Check, then open a case")).toBeVisible();
    expect(screen.getByRole("link", { name: "C-0009" })).toHaveAttribute("href", "/cases/9");
    expect(screen.getByText(/is for another alert/)).toBeVisible();
  });

  it("asks for an acknowledgement once the readings returned, not for a case", async () => {
    show(
      { cause: CAUSE, largest: null },
      { alert: { ...ALERT, condition_active: false, state: "RTN-Unacknowledged" } },
    );
    expect(await screen.findByText("Acknowledge the returned alert")).toBeVisible();
    expect(screen.queryByText("Inspect the bearing")).not.toBeInTheDocument();
  });

  it("asks each user for what the role may do", async () => {
    show({ cause: CAUSE, largest: null }, {}, { observe: "yes" });
    expect(await screen.findByText("Check it on site, add what you see")).toBeVisible();
  });

  it("offers to build a model only to those who may", async () => {
    show(
      { cause: null, largest: null },
      { model: undefined, band: null, health: null, alert: undefined },
      { view: "yes" },
    );
    expect(await screen.findByText("Ask a model engineer for a model")).toBeVisible();
  });

  it("names the model that is not yet in service", async () => {
    show(
      { cause: null, largest: null },
      {
        model: undefined,
        band: null,
        health: null,
        alert: undefined,
        inPreparation: {
          id: 7,
          latest: { version: 1, status: "Validated" },
        } as unknown as ModelSummary,
      },
    );
    expect(await screen.findByText("Model v1 is not yet in service")).toBeVisible();
    expect(screen.getByRole("link", { name: "v1, validated" })).toHaveAttribute(
      "href",
      "/models/7/versions/1",
    );
  });
});
