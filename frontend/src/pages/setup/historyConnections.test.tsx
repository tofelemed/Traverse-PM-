import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { job } from "../../test/answers";
import { ALERTS, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const REPORT = {
  layout: "long",
  preview: true,
  rows_read: 100,
  loaded: 0,
  duplicates: 0,
  rejected: 0,
  overlap: 10,
  reconciles: true,
  rejected_by_reason: {},
  unmapped_tags: {},
  tags_found: 1,
  first_ts: "2026-10-01T00:00:00Z",
  last_ts: "2026-10-02T00:00:00Z",
  problems: [],
  history: {
    connection: "plant-pi",
    tags: 3,
    readings: 100,
    without_value: 0,
    empty_tags: ["FIC2.PV"],
    failed_tags: { "FIC3.PV": "no such point" },
  },
};

const base = "/ingest/history-connections";

describe("history connections", () => {
  it("says what to do when the site has no such system", async () => {
    fakeApi({ ...sessionRoutes(true), [`GET ${base}`]: () => ({ status: 200, body: [] }) });
    renderApp("/setup/history?tab=connections");
    expect(
      await screen.findByText(/Upload files, or ask the system administrator/),
    ).toBeInTheDocument();
  });

  it("tests a connection, and checks a period before it is imported", async () => {
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      [`GET ${base}`]: () => ({
        status: 200,
        body: [{ name: "plant-pi", kind: "pi_web_api", source: "gw-1" }],
      }),
      [`POST ${base}/plant-pi/test`]: () => ({
        status: 200,
        body: { ok: false, message: "The server refused the sign-in" },
      }),
      [`POST ${base}/plant-pi/import`]: () => ({ status: 202, body: { job_id: 7, preview: true } }),
      "GET /jobs/7": () => ({
        status: 200,
        body: job(7, "ingest.history", "succeeded", { progress: 100, result: REPORT }),
      }),
      "GET /tags": () => ({ status: 200, body: { items: [], next_cursor: null } }),
    });
    renderApp("/setup/history?tab=connections");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Test plant-pi" }));
    expect(await screen.findByText("Not connected")).toBeInTheDocument();
    expect(screen.getByText("The server refused the sign-in")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Import from plant-pi" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Import" })).toBeDisabled();
    await user.type(dialog.getByLabelText("First day"), "2026-10-01");
    await user.type(dialog.getByLabelText("Last day"), "2026-10-01");
    await user.click(dialog.getByRole("button", { name: "Check first" }));
    expect(await dialog.findByText(/100 values read of 3 tags/)).toHaveTextContent("FIC2.PV");
    expect(dialog.getByText(/FIC3.PV was not read: no such point/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === `${base}/plant-pi/import`)?.body).toMatchObject({
      every_s: 60,
      preview: true,
      mode: "skip",
      tags: [],
    });
  });
});

describe("priority matrix", () => {
  it("saves only the cells that changed", async () => {
    const cells = ["A", "B", "C"].flatMap((criticality) =>
      ["Alert", "Warning"].map((severity) => ({ criticality, severity, priority: "P2" })),
    );
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /priority-matrix": () => ({ status: 200, body: cells }),
      "PUT /priority-matrix": () => ({ status: 200, body: ALERTS }),
    });
    renderApp("/admin?tab=priority");
    const user = userEvent.setup();
    await user.selectOptions(
      await screen.findByLabelText("Priority of alert on criticality A"),
      "P1",
    );
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/2 open alerts have a new priority/)).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "PUT").map((c) => c.body)).toEqual([
      { criticality: "A", severity: "Alert", priority: "P1" },
    ]);
  });
});
