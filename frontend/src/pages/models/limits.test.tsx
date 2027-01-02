import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { ModelDetail, ModelSummary, VersionApproval, VersionDetail } from "../../api/types";
import { NO_SCORES, alertRule, summaryOf } from "../../test/answers";
import { MODELS, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { changedLimits } from "./modelsModel";
import { waiting } from "./queueModel";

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

const TAG = "K101.TI1.PV";
const IN_SERVICE: VersionDetail = {
  id: 4,
  version: 1,
  status: "Deployed",
  algorithm: "aakr",
  created_at: "2026-10-01T00:00:00Z",
  status_changed_at: "2026-10-02T00:00:00Z",
  sensors: [11, 12, 13].map((id, i) => ({
    tag_id: id,
    source_name: `K101.TI${i + 1}.PV`,
    description: "",
    required: i === 0,
  })),
  params: { cycle_s: 60 },
  error: null,
  training_periods: [{ start: "2026-05-01T00:00:00Z", end: "2026-08-01T00:00:00Z" }],
  validation_period: { start: "2026-08-01T00:00:00Z", end: "2026-09-01T00:00:00Z" },
  mode_filters: [],
  metrics: null,
  artefact_sha256: null,
};
const ASKED: VersionApproval = {
  rules: {
    di: { warning: 18, alert: 30, persistence_n: 3, persistence_m: 5 },
    sensors: [],
  },
  note: "New seal",
  requested_by: "Eng",
  requested_at: "2026-10-21T08:00:00Z",
  approved_by: null,
  approved_at: null,
  approval_note: "",
  cannot_approve: null,
};

function live(change: Partial<ModelDetail> = {}, version = IN_SERVICE): ModelDetail {
  return {
    id: 9,
    asset_code: "K-101",
    name: "main",
    description: "",
    latest: summaryOf(version),
    in_service: summaryOf(version),
    runtime: null,
    alerts_30d: 0,
    approval_required: true,
    versions: [version],
    alert_rules: [
      alertRule({ id: 1, kind: "di", tag_id: null, warning: 12, alert: 20 }),
      alertRule({ id: 2, kind: "sensor", tag_id: 11, warning: 3, alert: 6 }),
    ],
    ...change,
  };
}

function routesFor(model: () => ModelDetail) {
  const routes = sessionRoutes(true);
  routes["GET /models/9"] = () => ({ status: 200, body: model() });
  routes["GET /versions/4/shadow"] = () => ({ status: 200, body: null });
  routes["GET /models/9/scores"] = () => ({
    status: 200,
    body: NO_SCORES,
  });
  routes["GET /models/9/status-periods"] = () => ({ status: 200, body: [] });
  routes["POST /versions/4/false-alerts"] = () => ({
    status: 200,
    body: {
      per_week: 0.2,
      allowed_per_week: 1,
      accepted: true,
      holdout_days: 30,
      uncertain: false,
      per_rule: true,
      rules: [],
    },
  });
  return routes;
}

describe("limits of a model in service", () => {
  it("names only the limits that change", () => {
    const before = {
      di: { warning: 12, alert: 20 },
      sensors: [{ tag: "A", warning: 3, alert: 5 }],
    };
    const after = { di: { warning: 12, alert: 20 }, sensors: [{ tag: "B", warning: 4, alert: 6 }] };
    expect(changedLimits(before, after)).toEqual([
      { name: "A", before: "|z| 3.0 and 5.0", after: "No rule" },
      { name: "B", before: "No rule", after: "|z| 4.0 and 6.0" },
    ]);
    expect(changedLimits(before, before)).toEqual([]);
  });

  it("sends new limits for approval instead of changing them", async () => {
    let model = live();
    const routes = routesFor(() => model);
    routes["POST /versions/4/approval-request"] = () => {
      model = live({ limits_requested: true }, { ...IN_SERVICE, approval: ASKED });
      return { status: 200, body: model };
    };
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/9/versions/1");
    await user.click(await screen.findByRole("button", { name: "Change limits" }));
    const dialog = await screen.findByRole("dialog");
    const send = within(dialog).getByRole("button", { name: "Request approval" });
    expect(send).toBeDisabled(); // nothing changed yet
    const alert = within(dialog).getByLabelText("DI alert (%)");
    await user.clear(alert);
    await user.type(alert, "10");
    expect(send).toBeDisabled(); // below the warning limit
    await user.clear(alert);
    await user.type(alert, "30");
    await user.click(within(dialog).getByLabelText(`|z| rule on ${TAG}`));
    await user.type(within(dialog).getByLabelText(/Note for the approver/), "New seal");
    await user.click(send);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.find((c) => c.path === "/versions/4/approval-request")?.body).toEqual({
      rules: {
        di: { warning: 12, alert: 30, persistence_n: 3, persistence_m: 5 },
        sensors: [],
      },
      note: "New seal",
    });
    expect(calls.some((c) => c.path === "/models/9/alert-rules")).toBe(false);
    const panel = await screen.findByRole("region", { name: /^New alert limits/ });
    expect(panel).toHaveTextContent("Awaiting approval");
  });

  it("saves them at once where no approval is needed", async () => {
    const routes = routesFor(() => live({ approval_required: false }));
    routes["PUT /models/9/alert-rules"] = () => ({ status: 200, body: live() });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/9/versions/1");
    await user.click(await screen.findByRole("button", { name: "Change limits" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByLabelText("|z| rule on K101.TI2.PV"));
    await user.click(within(dialog).getByRole("button", { name: "Save limits" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/models/9/alert-rules")?.body).toMatchObject({
        sensors: [
          { tag: TAG, warning: 3, alert: 6 },
          { tag: "K101.TI2.PV", warning: 3, alert: 5 },
        ],
      }),
    );
  });

  it("shows the second engineer what changes, to approve or decline", async () => {
    const routes = routesFor(() => live({}, { ...IN_SERVICE, approval: ASKED }));
    routes["POST /versions/4/approval"] = () => ({ status: 200, body: live() });
    routes["DELETE /versions/4/approval-request"] = () => ({ status: 200, body: live() });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/models/9/versions/1");
    const panel = await screen.findByRole("region", { name: /^New alert limits/ });
    const rows = within(panel).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual([
      "Deviation Index12.0 % and 20.0 %, 3 of 5 cycles18.0 % and 30.0 %, 3 of 5 cycles",
      `${TAG}|z| 3.0 and 6.0No rule`,
    ]);
    await user.click(within(panel).getByRole("button", { name: "Decline" }));
    let dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("The present limits stay in force.");
    await user.click(within(dialog).getByRole("button", { name: "Decline" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(within(panel).getByRole("button", { name: "Approve limits" }));
    dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/versions/4/approval")?.body).toEqual({
        requested_at: ASKED.requested_at,
        note: "",
      }),
    );
  });

  it("lets the requester only withdraw", async () => {
    const mine = { ...ASKED, cannot_approve: "A second engineer approves: you asked" };
    fakeApi(routesFor(() => live({}, { ...IN_SERVICE, approval: mine })));
    renderApp("/models/9/versions/1");
    expect(await screen.findByRole("button", { name: "Withdraw request" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Approve limits" })).not.toBeInTheDocument();
  });

  it("lists new limits before the versions that wait", () => {
    const draft = { ...IN_SERVICE, id: 5, version: 2, status: "Validated" };
    const both: ModelSummary = {
      ...live({ limits_requested: true, approval: "none" }),
      latest: draft,
    };
    expect(waiting([both]).map((w) => [w.step, w.version.version])).toEqual([
      ["limits", 1],
      ["none", 2],
    ]);
  });

  it("says since when a request waits, and asks no one to approve an own one", async () => {
    const at = "2026-10-20T03:29:00Z";
    const asked = (id: number, own: boolean) => ({
      ...MODELS[0]!,
      id,
      asset_code: `K-10${id}`,
      limits_requested: true,
      limits_request: { at, own },
    });
    const routes = sessionRoutes(true);
    routes["GET /models"] = () => ({ status: 200, body: [asked(1, false), asked(2, true)] });
    fakeApi(routes);
    renderApp("/reviews?tab=queue");
    const theirs = (await screen.findByRole("link", { name: /K-101/ })).closest("tr")!;
    const own = screen.getByRole("link", { name: /K-102/ }).closest("tr")!;
    expect(theirs).toHaveTextContent("Approve new limits");
    expect(own).toHaveTextContent("New limits requested");
    expect(own).not.toHaveTextContent("Approve");
    expect(theirs).toHaveTextContent("20 Oct"); // not the day of the deployment, 2 Oct
  });
});
