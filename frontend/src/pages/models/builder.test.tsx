import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Maintenance } from "../../api/maintenance";
import type { Outage } from "../../api/outages";
import type { ModelDetail, Tag, TrainingData, VersionDetail } from "../../api/types";
import { alertRule, job, summaryOf } from "../../test/answers";
import { type Call, MODELS, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import {
  alertRules,
  applyTemplate,
  changed,
  draftFromModel,
  dutyMovedByFaults,
  fromLocalInput,
  furthestStep,
  newDraft,
  nothingLeft,
  stepProblems,
  toDefinition,
  trainingTrend,
  validationReport,
  withinHistory,
  withProposedLimits,
} from "./builderModel";

vi.mock("../../components/charting", () => ({
  echarts: {
    init: vi.fn(() => ({
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
      isDisposed: () => false,
      getZr: () => ({ on: vi.fn(), off: vi.fn() }),
    })),
    connect: vi.fn(),
  },
  chartColors: () => ({}),
}));

const NOW = new Date("2026-10-21T10:00:00Z");

function tag(id: number, name: string, role: string | null): Tag {
  return {
    id,
    source: "gw",
    source_name: name,
    asset_id: 6,
    asset_code: "K-101",
    description: `${name} description`,
    unit: "°C",
    range_lo: 0,
    range_hi: 200,
    interval_s: 60,
    alarm_lo: null,
    alarm_hi: null,
    trip_lo: null,
    trip_hi: null,
    takes_zones: false,
    zone_ab: null,
    zone_bc: null,
    zone_cd: null,
    role,
  };
}

const TAGS = [
  tag(11, "K101.TI1.PV", "de_bearing_temp"),
  tag(12, "K101.TI2.PV", null),
  tag(13, "K101.TI3.PV", null),
];

function version(id: number, n: number, status: string): VersionDetail {
  return {
    id,
    version: n,
    status,
    algorithm: "median",
    created_at: "2026-10-01T00:00:00Z",
    status_changed_at: null,
    sensors: [
      { tag_id: 11, source_name: "K101.TI1.PV", description: "", required: true },
      { tag_id: 12, source_name: "K101.TI2.PV", description: "", required: false },
      { tag_id: 13, source_name: "K101.TI3.PV", description: "", required: false },
    ],
    params: { cycle_s: 30, seed: 42 },
    error: null,
    training_periods: [{ start: "2026-05-01T00:00:00Z", end: "2026-08-01T00:00:00Z" }],
    validation_period: { start: "2026-08-01T00:00:00Z", end: "2026-09-01T00:00:00Z" },
    mode_filters: ["K101.TI2.PV > 10"],
    metrics: { training_cycles: 1000, training_retained: 900 },
    artefact_sha256: null,
  };
}

function detail(versions: ReturnType<typeof version>[]): ModelDetail {
  return {
    id: 9,
    asset_code: "K-101",
    name: "main",
    description: "whole machine",
    latest: summaryOf(versions[versions.length - 1]!),
    in_service: null,
    runtime: null,
    alerts_30d: 0,
    approval_required: false,
    versions,
    alert_rules: [
      alertRule({ id: 1, kind: "di", tag_id: null, warning: 12, alert: 20 }),
      alertRule({ id: 2, kind: "sensor", tag_id: 11, warning: 3, alert: 6 }),
    ],
  };
}

/** A training that raises few false alerts on its held-back days. */
const FEW_FALSE_ALERTS = {
  per_week: 0.5,
  allowed_per_week: 1,
  accepted: true,
  holdout_days: 30,
  uncertain: false,
  per_rule: true,
  rules: [],
};

describe("builder rules (UC-05)", () => {
  it("asks again whether the equipment was healthy when the periods change", () => {
    const confirmed = { ...newDraft("K-101", NOW), healthyConfirmed: true };
    expect(changed(confirmed, { ...confirmed, name: "bearings" }).healthyConfirmed).toBe(true);
    const later = [{ start: "2026-06-01T00:00", end: "2026-07-01T00:00" }];
    expect(changed(confirmed, { ...confirmed, training: later }).healthyConfirmed).toBe(false);
  });

  it("proposes periods inside the stored history, and never moves chosen ones", () => {
    const draft = newDraft("K-101", NOW);
    const last = NOW.getTime() - 5 * 86_400_000;
    const first = last - 60 * 86_400_000;
    const inside = withinHistory(draft, first, last);
    const at = (text: string) => fromLocalInput(text).getTime();
    expect(at(inside.training[0]!.start)).toBeGreaterThanOrEqual(first);
    expect(at(inside.validation.end)).toBeLessThanOrEqual(last + 60_000);
    expect(inside.training[0]!.end).toBe(inside.validation.start);
    const chosen = { ...draft, periodsUnchosen: false };
    expect(withinHistory(chosen, first, last)).toBe(chosen);
  });

  it("checks each step before Next", () => {
    const draft = newDraft("", NOW);
    expect(stepProblems(1, draft)).toEqual([
      "Choose the equipment",
      "Select at least 3 sensors: the model estimates each sensor from the others",
    ]);
    const overlapping = {
      ...draft,
      training: [{ start: "2026-06-01T00:00", end: "2026-09-01T00:00" }],
      validation: { start: "2026-08-01T00:00", end: "2026-10-01T00:00" },
      cycleS: 5,
    };
    expect(stepProblems(2, overlapping)).toEqual([
      "Training period 1 overlaps the validation period",
      "The scoring cycle must be a whole number of seconds, at least 10",
    ]);
    expect(stepProblems(2, { ...draft, training: [{ start: "", end: "" }] })).toEqual([
      "Training period 1 needs a start and an end",
    ]);
    expect(stepProblems(2, draft)).toEqual([]);
    expect(stepProblems(3, { ...draft, settleMin: 60 })).toEqual([
      "A settling time needs an operating-mode filter that tells a start",
    ]);
    expect(stepProblems(3, { ...draft, settleMin: -1, modeFilters: ["M > 1"] })).toEqual([
      "The settling time must be from 0 minutes to 7 days",
    ]);
    expect(stepProblems(5, { ...draft, di: { warning: 30, alert: 20, n: 4, m: 3 } })).toEqual([
      "DI: the warning limit must be above 0 and below the alert limit",
      "Persistence needs whole numbers with 2 ≤ n ≤ m",
    ]);
  });

  it("asks for an emptied limit instead of calling it wrong", () => {
    const draft = { ...newDraft("K-101", NOW), di: { warning: NaN, alert: 20, n: 3, m: 5 } };
    expect(stepProblems(5, draft)).toEqual(["Enter the warning limit of DI"]);
  });

  it("says when maintenance or an outage leaves nothing of a period, and when that ends", () => {
    const draft = {
      ...newDraft("K-101", NOW),
      training: [{ start: "2026-09-01T00:00", end: "2026-10-01T00:00" }],
      validation: { start: "2026-10-01T00:00", end: "2026-10-02T00:00" },
    };
    const work = (start: string, end: string | null, baseline = false) =>
      ({
        start_at: `${start}:00Z`,
        end_at: end && `${end}:00Z`,
        fault_from: null,
        new_baseline: baseline,
      }) as Maintenance;
    const outage = (start: string, end: string) =>
      ({ start_at: `${start}:00Z`, end_at: `${end}:00Z`, reason: "Shutdown" }) as Outage;
    expect(nothingLeft(draft, [work("2026-09-05T00:00", "2026-09-06T00:00")])).toBeNull();
    // It ends after the chosen periods: their own end would be no help.
    expect(nothingLeft(draft, [work("2026-09-30T00:00", "2026-10-04T21:54")])).toBe(
      "Maintenance leaves nothing of the validation period. Choose periods after 4 Oct 2026 21:54.",
    );
    expect(nothingLeft(draft, [work("2026-09-30T08:00", null)])).toBe(
      "Maintenance leaves nothing of the validation period. The work of 30 Sep 2026 is still under way.",
    );
    expect(nothingLeft(draft, [work("2026-10-01T06:00", "2026-10-01T18:00", true)])).toBe(
      "Maintenance leaves nothing of the training period. Choose periods after 1 Oct 2026 18:00.",
    );
    expect(nothingLeft(draft, [], [outage("2026-09-30T00:00", "2026-10-03T00:00")])).toBe(
      "A planned outage leaves nothing of the validation period. Choose periods after 3 Oct 2026 00:00.",
    );
    expect(nothingLeft({ ...draft, training: [{ start: "", end: "" }] }, [])).toBeNull();
  });

  it("starts a new version from the latest version and the model's limits", () => {
    const draft = draftFromModel(detail([version(3, 1, "Deployed")]), NOW);
    expect(draft.sensors).toEqual([
      { tag: "K101.TI1.PV", required: true },
      { tag: "K101.TI2.PV", required: false },
      { tag: "K101.TI3.PV", required: false },
    ]);
    expect(draft.cycleS).toBe(30);
    expect(draft.modeFilters).toEqual(["K101.TI2.PV > 10"]);
    expect(draft.di).toEqual({ warning: 12, alert: 20, n: 3, m: 5 });
    expect(draft.sensorRules).toEqual([{ tag: "K101.TI1.PV", warning: 3, alert: 6 }]);
    const definition = toDefinition(draft, false);
    expect(definition.training_periods).toEqual([
      { start: "2026-05-01T00:00:00.000Z", end: "2026-08-01T00:00:00.000Z" },
    ]);
    expect(definition.params).toEqual({
      cycle_s: 30,
      seed: 42,
      settle_s: 0,
      duty_sensors: [],
    });
    // A duty sensor that was taken out of the model is dropped with it.
    const duty = ["K101.TI1.PV", "K101.FI1.PV"];
    expect(toDefinition({ ...draft, dutySensors: duty }, false).params).toMatchObject({
      duty_sensors: ["K101.TI1.PV"],
    });
    expect(toDefinition({ ...draft, settleMin: 90 }, false).params).toMatchObject({
      settle_s: 5400,
    });
    expect(definition.algorithm).toBe("median");
    expect(toDefinition(newDraft("K-101", NOW), false)).not.toHaveProperty("algorithm");
    expect(definition).not.toHaveProperty("alert_rules");
    expect(toDefinition(draft, true).alert_rules).toEqual(alertRules(draft));
  });

  it("applies the asset-type template: every role-mapped tag", () => {
    const draft = { ...newDraft("K-101", NOW), sensors: [{ tag: "K101.TI1.PV", required: true }] };
    const phase = { ...tag(14, "K101.ZI1.PV", "de_vibration_phase"), unit: "deg" };
    const sensors = applyTemplate(draft, [...TAGS, phase]).sensors;
    expect(sensors).toEqual([{ tag: "K101.TI1.PV", required: true }]); // 359° is next to 1°
  });

  it("names the faults that would stop the scoring through a duty sensor", () => {
    const tags = [
      { source_name: "K101.FI1.PV", role: "flow" },
      { source_name: "K101.SI1.PV", role: "speed" },
      { source_name: "K101.XI1.PV", role: null },
    ];
    const mode = (name: string, role: string) => ({
      name,
      symptoms: [{ role, direction: "down" as const, weight: 1, need: "usual" as const }],
    });
    const library = [mode("Impeller wear", "flow"), mode("Seal wear", "seal_leakage")];
    const all = tags.map((t) => t.source_name);
    expect(dutyMovedByFaults(all, tags, library)).toEqual([
      { tag: "K101.FI1.PV", modes: "impeller wear" },
    ]);
    const more = ["Cavitation", "Blocked strainer", "Recycle open"].map((n) => mode(n, "flow"));
    expect(dutyMovedByFaults(all, tags, [...library, ...more])[0]!.modes).toBe(
      "impeller wear, cavitation and 2 more",
    );
    expect(dutyMovedByFaults([], tags, library)).toEqual([]);
  });

  it("knows how far a saved model can go", () => {
    const draft = draftFromModel(detail([version(3, 1, "Deployed")]), NOW);
    expect(furthestStep(undefined, newDraft("", NOW))).toBe(1);
    expect(furthestStep(detail([version(3, 1, "Training")]), draft)).toBe(4);
    expect(furthestStep(detail([version(3, 1, "Validated")]), draft)).toBe(6);
    expect(furthestStep(detail([version(3, 1, "Deployed")]), draft)).toBe(3);
  });

  it("draws the training data broken across gaps, shading mostly excluded buckets", () => {
    const data = {
      bucket_s: 3600,
      buckets: ["2026-06-01T00:00:00Z", "2026-06-01T01:00:00Z", "2026-06-01T05:00:00Z"],
      excluded: [0.9, 0.6, 0],
      values: { A: [1, 2, 3] },
    } as unknown as TrainingData;
    const trend = trainingTrend(data, "A");
    const h = (n: number) => Date.parse("2026-06-01T00:00:00Z") + n * 3_600_000;
    expect(trend.points).toEqual([
      [h(0), 1],
      [h(1), 2],
      [h(2), null],
      [h(5), 3],
    ]);
    expect(trend.excluded).toEqual([{ from: h(0), to: h(2), reason: "Excluded from training" }]);
    expect([trend.from, trend.to]).toEqual([h(0), h(6)]);
  });
});

const PREVIEW: TrainingData = {
  cycle_s: 60,
  cycles: 10_000,
  retained: 7_800,
  mode_removed: 2_000,
  quality_removed: 150,
  maintenance: [],
  outages: [
    {
      start: "2026-09-03T06:00:00Z",
      end: "2026-09-05T06:00:00Z",
      reason: "Cooling-water shutdown",
    },
  ],
  excluded_removed: 0,
  outlier_removed: 40,
  multivariate_removed: 10,
  clusters: [5_000, 2_500, 300],
  blocked: null,
  sensors: [
    {
      source_name: "K101.TI1.PV",
      description: "",
      required: true,
      usable_share: 0.99,
      flagged: false,
    },
  ],
  bucket_s: 3600,
  buckets: ["2026-06-01T00:00:00Z", "2026-06-01T01:00:00Z"],
  excluded: [0, 1],
  values: { "K101.TI1.PV": [80, 81] },
};

const REPORT = {
  cycles: 40_000,
  di_percentiles: { P50: 4.1, P95: 7.9, P99: 10.0, "P99.9": 14.0 },
  outside_envelope: 0.004,
  proposed: { di_warning: 12, di_alert: 21, sensor_warning: 3, sensor_alert: 5 },
  alerts: 6,
  alerts_per_week: 1.5,
  warning:
    "About 1.5 false alerts per week are expected with these limits on normal operation (more than one a week). Review the training data or raise the limits.",
  sensors: { "K101.TI1.PV": { nrmse: 0.021, bias: -0.01 } },
};

describe("validation report (plan 7.3)", () => {
  it("reads the report, and puts its proposed limits in the draft once per version", () => {
    expect(validationReport(null)).toBeNull();
    expect(validationReport({ training_cycles: 5 })).toBeNull(); // trained before 7.3
    const report = validationReport({ validation: REPORT })!;
    const draft = newDraft("K-101");
    const proposed = withProposedLimits(draft, 4, report);
    expect(proposed.di).toMatchObject({ warning: 12, alert: 21, n: 3, m: 5 });
    const edited = { ...proposed, di: { ...proposed.di, warning: 13 } };
    expect(withProposedLimits(edited, 4, report)).toBe(edited); // the engineer's edit stays
    expect(withProposedLimits(edited, 5, report).di.warning).toBe(12); // a new version
  });

  it("never lets a proposal replace limits a model has saved", () => {
    const report = validationReport({ validation: REPORT })!;
    const saved = detail([version(30, 1, "Validated")]); // its DI rule: warning 12, alert 20
    const kept = draftFromModel(saved, NOW);
    expect(kept.proposedFor).toBe(30);
    expect(withProposedLimits(kept, 30, report)).toBe(kept);
    expect(kept.di).toMatchObject({ warning: 12, alert: 20 });
    // a model left while training has no rules yet: the limits step fills the proposal
    const unsaved = draftFromModel({ ...saved, alert_rules: [] }, NOW);
    expect(unsaved.proposedFor).toBeNull();
    expect(withProposedLimits(unsaved, 30, report).di).toMatchObject({ warning: 12, alert: 21 });
  });

  it("shows the report after training and starts the limits from its proposal", async () => {
    const routes = sessionRoutes(true);
    const base = version(30, 1, "Validated");
    const validated = { ...base, metrics: { ...base.metrics, validation: REPORT } };
    // a new model: no limits saved yet, so they start from the proposal
    const fresh = { ...detail([validated]), alert_rules: [] };
    routes["GET /models/9"] = () => ({ status: 200, body: fresh });
    routes["GET /tags"] = () => ({ status: 200, body: { items: TAGS, next_cursor: null } });
    routes["POST /versions/30/false-alerts"] = () => ({ status: 200, body: FEW_FALSE_ALERTS });
    fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/9/build/4");

    expect(await screen.findByRole("heading", { name: "Validation report" })).toBeVisible();
    expect(screen.getByText(/P99 10.0/)).toBeInTheDocument();
    expect(screen.getByText(/DI 12 and 21 %/)).toBeInTheDocument();
    expect(screen.getByText("0.4 % of cycles")).toBeInTheDocument();
    expect(screen.getByText(/1.5 false alerts per week/, { selector: "p" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));

    expect(await screen.findByLabelText("DI warning (%)")).toHaveValue("12");
    expect(screen.getByLabelText("DI alert (%)")).toHaveValue("21");
    await user.clear(screen.getByLabelText("DI warning (%)"));
    await user.type(screen.getByLabelText("DI warning (%)"), "9");
    expect(screen.getByText(/Below the proposed 12 %/)).toBeInTheDocument();
  });

  it("starts the limits from the proposal when the engineer comes back after training", async () => {
    localStorage.clear(); // no draft kept from an earlier visit
    const routes = sessionRoutes(true);
    const base = version(30, 1, "Validated");
    const validated = { ...base, metrics: { ...base.metrics, validation: REPORT } };
    const fresh = { ...detail([validated]), alert_rules: [] };
    routes["GET /models/9"] = () => ({ status: 200, body: fresh });
    routes["GET /tags"] = () => ({ status: 200, body: { items: TAGS, next_cursor: null } });
    routes["POST /versions/30/false-alerts"] = () => ({ status: 200, body: FEW_FALSE_ALERTS });
    fakeApi(routes);
    renderApp("/models/9/build/5"); // straight to the limits, step 4 never left by Next

    expect(await screen.findByLabelText("DI warning (%)")).toHaveValue("12");
    expect(screen.getByLabelText("DI alert (%)")).toHaveValue("21");
  });
});

describe("SCR-06 model builder", () => {
  beforeEach(() => window.localStorage.clear());

  it("builds a new model to training: sensors, periods, cleansing, then the job", async () => {
    const routes = sessionRoutes(true);
    let saved: ModelDetail = detail([version(30, 1, "Draft")]);
    routes["GET /tags"] = () => ({ status: 200, body: { items: TAGS, next_cursor: null } });
    routes["GET /models"] = () => ({ status: 200, body: [] });
    routes["POST /models/training-data"] = () => ({ status: 200, body: PREVIEW });
    routes["POST /models"] = () => ({ status: 201, body: saved });
    routes["POST /models/9/versions"] = () => {
      saved = detail([version(30, 1, "Training")]);
      return { status: 202, body: { version: saved.latest, job_id: 5 } };
    };
    routes["GET /tags/11/trend"] = () => ({ status: 200, body: { ts: [], mean: [] } });
    routes["GET /models/9"] = () => ({ status: 200, body: saved });
    routes["GET /jobs/5"] = () => ({
      status: 200,
      body: job(5, "model.train", "running", { progress: 40 }),
    });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/new/build/1?asset=K-101");

    const next = await screen.findByRole("button", { name: "Next" });
    await user.click(next);
    expect(
      await screen.findByText(
        "Select at least 3 sensors: the model estimates each sensor from the others",
      ),
    ).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: /Apply equipment-type template \(1 tags\)/ }),
    );
    await user.click(screen.getByRole("checkbox", { name: "K101.TI1.PV required" }));
    await user.click(screen.getByRole("checkbox", { name: "Use K101.TI2.PV" }));
    await user.click(screen.getByRole("checkbox", { name: "Use K101.TI3.PV" }));
    await user.click(next);

    await screen.findByLabelText("Validation from");
    await user.click(screen.getByRole("button", { name: "Next" }));

    const summary = await screen.findByRole("table", { name: "Training data summary" });
    expect(within(summary).getByText(/78\.0 %/)).toBeInTheDocument();
    const rules = screen.getByRole("table", { name: "Cleansing rules applied" });
    expect(within(rules).getByText("20.0 % removed")).toBeInTheDocument();
    expect(within(rules).getByText("0.4 % removed")).toBeInTheDocument(); // outliers
    expect(within(rules).getByRole("row", { name: /^Planned outage/ })).toHaveTextContent(
      "Cooling-water shutdown, 03 Sep 06:00 to 05 Sep 06:00",
    );
    expect(within(summary).getByText(/3 operating clusters: 64 %, 32 %, 4 %/)).toBeInTheDocument();
    expect(within(summary).getByText(/Cluster 3 holds under 5 %/)).toBeInTheDocument();

    // A period left out by its times (the keyboard route to dragging on the trend).
    await user.click(screen.getByRole("button", { name: "Add an excluded period" }));
    expect(screen.getByRole("group", { name: "Excluded period 1" })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        calls.some(
          (c: Call) =>
            c.path === "/models/training-data" &&
            (c.body as { exclusion_periods: unknown[] }).exclusion_periods.length === 1,
        ),
      ).toBe(true),
    );
    await user.click(screen.getByRole("checkbox", { name: /healthy in the training periods/ }));
    await user.click(screen.getByRole("button", { name: "Train model" }));

    expect(await screen.findByText("Training: 40 %")).toBeInTheDocument();
    const save = calls.find((c: Call) => c.method === "POST" && c.path === "/models")!;
    expect(save.body).toMatchObject({
      asset: "K-101",
      name: "main",
      sensors: [
        { tag: "K101.TI1.PV", required: true },
        { tag: "K101.TI2.PV", required: false },
        { tag: "K101.TI3.PV", required: false },
      ],
      alert_rules: { di: { warning: 15, alert: 25 } }, // nothing in service: saved now
    });
    expect((save.body as { exclusion_periods: unknown[] }).exclusion_periods).toHaveLength(1);
    // The draft moved to the saved model, so it survives leaving the page.
    expect(window.localStorage.getItem("pmp.builder.1.9")).toContain('"jobId":5');
    expect(window.localStorage.getItem("pmp.builder.1.new")).toBeNull();
  });

  it("says at once that work under way leaves nothing of a period, and stops there", async () => {
    const routes = sessionRoutes(true);
    routes["GET /tags"] = () => ({ status: 200, body: { items: TAGS, next_cursor: null } });
    routes["GET /tags/11/trend"] = () => ({ status: 200, body: { ts: [], mean: [] } });
    routes["GET /models"] = () => ({ status: 200, body: [] });
    const work = {
      id: 1,
      kind: "repair",
      start_at: "2020-01-05T06:00:00Z",
      end_at: null,
      fault_from: null,
      description: "",
      new_baseline: false,
      case_id: null,
      case_number: null,
      recorded_by: null,
    };
    routes["GET /assets/6/maintenance"] = () => ({ status: 200, body: [work] });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/new/build/1?asset=K-101");
    for (const t of [1, 2, 3])
      await user.click(await screen.findByRole("checkbox", { name: `Use K101.TI${t}.PV` }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Maintenance leaves nothing of the training period. The work of 5 Jan 2020 is still under way.",
    );
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    expect(calls.some((c) => c.path === "/models/training-data")).toBe(false);
  });

  it("does not let a new model take an existing model's name", async () => {
    const routes = sessionRoutes(true);
    routes["GET /tags"] = () => ({ status: 200, body: { items: TAGS, next_cursor: null } });
    routes["GET /models"] = () => ({
      status: 200,
      body: MODELS.map((m) => ({ ...m, name: "main" })),
    });
    fakeApi(routes);
    renderApp("/models/new/build/1?asset=K-101");
    expect(
      await screen.findByText(/K-101 already has a model named “main”. Choose another name/),
    ).toBeInTheDocument();
  });

  it("deploys a validated version after confirming, saving the limits first when one is in service", async () => {
    const routes = sessionRoutes(true);
    const model = detail([version(3, 1, "Deployed"), version(4, 2, "Validated")]);
    routes["GET /versions/4/shadow"] = () => ({ status: 200, body: null }); // never ran in shadow
    routes["GET /models/9"] = () => ({ status: 200, body: model });
    routes["PUT /models/9/alert-rules"] = () => ({ status: 200, body: model });
    routes["POST /versions/4/deploy"] = () => ({ status: 200, body: model });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/9/build/6");

    await user.click(await screen.findByRole("button", { name: "Deploy version 2" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("replaces version 1 from the next cycle");
    await user.click(within(dialog).getByRole("button", { name: "Deploy" }));
    await waitFor(() =>
      expect(calls.map((c) => `${c.method} ${c.path}`)).toContain("POST /versions/4/deploy"),
    );
    const order = calls.map((c) => `${c.method} ${c.path}`);
    expect(order.indexOf("PUT /models/9/alert-rules")).toBeLessThan(
      order.indexOf("POST /versions/4/deploy"),
    );
    expect(await screen.findByRole("heading", { level: 1, name: /v2$/ })).toBeInTheDocument();
  });

  it("deploys only with the limits a second engineer approved", async () => {
    const limits = {
      di: { warning: 12, alert: 20, persistence_n: 3, persistence_m: 5 },
      sensors: [{ tag: "K101.TI1.PV", warning: 3, alert: 6 }],
    };
    const approval = {
      rules: limits,
      note: "",
      requested_by: "Eng",
      requested_at: "2026-10-21T08:00:00Z",
      approved_by: null as string | null,
      approved_at: null as string | null,
      approval_note: "",
      cannot_approve: null,
    };
    const base = version(4, 1, "Validated");
    const routes = sessionRoutes(true);
    let model: ModelDetail = {
      ...detail([base]),
      in_service: null,
      approval: "none",
      approval_required: true,
    };
    routes["GET /models/9"] = () => ({ status: 200, body: model });
    routes["POST /versions/4/approval-request"] = () => {
      model = { ...model, approval: "requested", versions: [{ ...base, approval }] };
      return { status: 200, body: model };
    };
    routes["GET /versions/4/shadow"] = () => ({ status: 200, body: null });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    const { unmount } = renderApp("/models/9/build/6");

    await user.click(await screen.findByRole("button", { name: "Request approval" }));
    expect(screen.queryByRole("button", { name: "Deploy version 1" })).not.toBeInTheDocument();
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Note for the approver/), "Trained on May");
    await user.click(within(dialog).getByRole("button", { name: "Request approval" }));
    expect(await screen.findByText(/Awaiting approval since/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Request approval" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deploy version 1" })).not.toBeInTheDocument();
    const sent = calls.find((c) => c.path === "/versions/4/approval-request")!.body;
    expect(sent).toMatchObject({ rules: approval.rules, note: "Trained on May" });
    unmount();

    const given = { ...approval, approved_by: "Amy", approved_at: "2026-10-21T09:00:00Z" };
    model = { ...model, approval: "approved", versions: [{ ...base, approval: given }] };
    const again = renderApp("/models/9/build/6");
    expect(await screen.findByText(/Approved by Amy/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Deploy version 1" })).toBeEnabled();
    again.unmount();

    // Approved with other limits than those on screen: a new request is needed.
    const other = { ...given, rules: { ...limits, di: { ...limits.di, alert: 30 } } };
    model = { ...model, versions: [{ ...base, approval: other }] };
    renderApp("/models/9/build/6");
    expect(await screen.findByText(/The limits differ from those approved/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Request approval" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Deploy version 1" })).not.toBeInTheDocument();
  });

  it("lets the second engineer approve on the version page, and nobody else", async () => {
    const base = version(4, 1, "Validated");
    const approval = {
      rules: { di: { warning: 12, alert: 20 }, sensors: [] },
      note: "Trained on May",
      requested_by: "Eng",
      requested_at: "2026-10-21T08:00:00Z",
      approved_by: null,
      approved_at: null,
      approval_note: "",
      cannot_approve: null as string | null,
    };
    const routes = sessionRoutes(true);
    const waiting = (cannot: string | null): ModelDetail => ({
      ...detail([{ ...base, approval: { ...approval, cannot_approve: cannot } }]),
      in_service: null,
      approval: "requested",
      approval_required: true,
    });
    let model = waiting(null);
    routes["GET /models/9"] = () => ({ status: 200, body: model });
    const rule = { kind: "di", tag_id: null, source_name: null, warning: 12, per_week: 2.3 };
    routes["GET /versions/4/shadow"] = () => ({
      status: 200,
      body: {
        start: "2026-10-18T09:00:00Z",
        end: "2026-10-21T09:00:00Z",
        cycles: 4320,
        running: 4104,
        days: 2.85,
        recommended_days: 7,
        enough: false,
        alerts: { ...FEW_FALSE_ALERTS, per_week: 2.3, rules: [{ ...rule, alerts: 1 }] },
        in_service_alerts: 0,
      },
    });
    routes["POST /versions/4/approval"] = () => ({ status: 200, body: model });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    const { unmount } = renderApp("/models/9/versions/1");

    expect(await screen.findByText(/Eng, .*: Trained on May/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deploy v1" })).not.toBeInTheDocument();
    const shadow = await screen.findByRole("region", { name: /^Shadow operation/ });
    expect(shadow).toHaveTextContent("2.9 days (95 % of the cycles)");
    expect(shadow).toHaveTextContent("1 alert (2.3 a week): Deviation Index 1");
    expect(screen.getByText(/At least 7 days are recommended/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Approve v1" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/versions/4/approval")?.body).toEqual({
        requested_at: approval.requested_at,
        note: "",
      }),
    );
    unmount();

    model = waiting("A second engineer approves: you built this version");
    renderApp("/models/9/versions/1");
    expect(await screen.findByText(/you built this version/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve v1" })).not.toBeInTheDocument();
  });
});
