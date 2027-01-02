import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { ImportProfile } from "../../api/profiles";
import type { Tag } from "../../api/types";
import { job, quietSource } from "../../test/answers";
import { ADMIN, QUIET, fakeApi } from "../../test/fakeApi";
import { UploadDialog } from "./HistoryPage";
import { ProfileEditor } from "./ProfileEditor";
import {
  DEFAULT_SETTINGS,
  detectDelimiter,
  profileBody,
  profileForm,
  profileProblems,
  settingsSummary,
} from "./profileForm";

const tag = (id: number, name: string, unit: string): Tag => ({
  id,
  source: "gw-b",
  source_name: name,
  asset_id: 1,
  asset_code: "P-410",
  description: "",
  unit,
  range_lo: 0,
  range_hi: 100,
  interval_s: 60,
  alarm_lo: null,
  alarm_hi: null,
  trip_lo: null,
  trip_hi: null,
  takes_zones: false,
  zone_ab: null,
  zone_bc: null,
  zone_cd: null,
  role: null,
});
const TAGS = [tag(1, "P-410.TI1.PV", "°C"), tag(2, "P-410.PI2.PV", "bar")];
const STAMP = { updated_at: "2026-11-24T10:00:00Z", updated_by: 1 };
const DCS: ImportProfile = {
  id: 5,
  name: "DCS export",
  description: "",
  source: "gw-b",
  settings: {
    ...DEFAULT_SETTINGS,
    ts_column: "Timestamp",
    delimiter: ";",
    decimal: ",",
    ts_format: "%d/%m/%Y %H:%M",
    timezone: "Asia/Dubai",
  },
  aliases: { P410_TI_01: "P-410.TI1.PV" },
  units: { "P-410.TI1.PV": { from_unit: "°f" } },
  ...STAMP,
};

function wrap(ui: React.ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={createMemoryRouter([{ path: "/", element: ui }])} />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

describe("import profile form", () => {
  it("detects the separator and summarises the settings", () => {
    expect(detectDelimiter("Timestamp;Point;Val;Status")).toBe(";");
    expect(detectDelimiter("ts\ttag\tvalue")).toBe("\t");
    expect(detectDelimiter("ts,tag,value")).toBe(",");
    expect(settingsSummary(DCS.settings)).toBe(
      "Layout detected, Semicolon separated, decimal comma, times as 31/01/2026 13:45, in Asia/Dubai",
    );
  });

  it("adds the names a check could not find as aliases to fill in", () => {
    const form = profileForm(DCS, { source: "gw-b", names: ["P410_TI_01", "P410_PI_02"] });
    expect(form.aliases).toEqual([
      { file: "P410_TI_01", tag: "P-410.TI1.PV" },
      { file: "P410_PI_02", tag: "" },
    ]);
    expect(profileProblems(form)).toEqual([
      "Each alias needs the name in the file and a registry tag.",
    ]);
    form.aliases[1]!.tag = "P-410.PI2.PV";
    form.units.push({
      tag: "P-410.PI2.PV",
      mode: "custom",
      from_unit: "",
      scale: "0",
      offset: "1",
    });
    expect(profileProblems(form)).toEqual([
      "P-410.PI2.PV: the scale is a number other than 0 and the offset a number.",
    ]);
    form.units[1]!.scale = "0.0689";
    expect(profileBody(form)).toMatchObject({
      aliases: { P410_TI_01: "P-410.TI1.PV", P410_PI_02: "P-410.PI2.PV" },
      units: {
        "P-410.TI1.PV": { from_unit: "°f" },
        "P-410.PI2.PV": { scale: 0.0689, offset: 1 },
      },
    });
  });
});

describe("import profile editor", () => {
  it("saves a new profile with an alias and a unit conversion", async () => {
    const { calls } = fakeApi({
      "GET /import-profiles/units": () => ({ status: 200, body: ["°c", "°f", "bar", "psi"] }),
      "POST /import-profiles": (c) => ({
        status: 201,
        body: { id: 9, ...STAMP, ...(c.body as object) },
      }),
    });
    let closed = false;
    const user = wrap(
      <ProfileEditor
        profile={null}
        sources={["gw-b"]}
        tags={TAGS}
        onClose={() => (closed = true)}
      />,
    );
    await user.type(screen.getByLabelText("Profile name"), "DCS export");
    await user.selectOptions(screen.getByLabelText("Separator"), ";");
    await user.click(screen.getByRole("button", { name: "Add an alias" }));
    await user.type(screen.getByLabelText("Alias 1: name in the file"), "P410_PI_02");
    await user.selectOptions(screen.getByLabelText("Alias 1: registry tag"), "P-410.PI2.PV");
    await user.click(screen.getByRole("button", { name: "Add a unit rule" }));
    await user.selectOptions(screen.getByLabelText("Unit rule 1: registry tag"), "P-410.PI2.PV");
    const row = screen.getByLabelText("Unit rule 1: registry tag").closest("tr")!;
    expect(within(row).getAllByRole("cell")[1]).toHaveTextContent("bar"); // the registry unit
    await screen.findByRole("option", { name: "psi" });
    await user.selectOptions(screen.getByLabelText("Unit rule 1: unit in the file"), "psi");
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(closed).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({
      name: "DCS export",
      description: "",
      source: "gw-b",
      settings: { ...DEFAULT_SETTINGS, delimiter: ";" },
      aliases: { P410_PI_02: "P-410.PI2.PV" },
      units: { "P-410.PI2.PV": { from_unit: "psi" } },
    });
  });

  it("shows what the server refused", async () => {
    fakeApi({
      "GET /import-profiles/units": () => ({ status: 200, body: [] }),
      "PUT /import-profiles/5": () => ({
        status: 400,
        body: {
          title: "Import profile refused",
          status: 400,
          code: "profile_refused",
          problems: ["Units for P-410.TI1.PV: bar (pressure) cannot be converted to °C"],
        },
      }),
    });
    const user = wrap(
      <ProfileEditor profile={DCS} sources={["gw-b"]} tags={TAGS} onClose={() => {}} />,
    );
    await user.click(screen.getByRole("button", { name: "Save profile" }));
    expect(
      await screen.findByText("Units for P-410.TI1.PV: bar (pressure) cannot be converted to °C"),
    ).toBeInTheDocument();
  });
});

describe("history upload with a profile", () => {
  it("reads the file with the profile and maps unknown names as aliases, then checks again", async () => {
    let profile = DCS;
    let previews = 0;
    const { calls } = fakeApi({
      "GET /auth/me": () => ({ status: 200, body: { user: ADMIN, csrf_token: "c" } }),
      "GET /ingest/health": (c) => {
        const none = QUIET["GET /ingest/health"]!(c) as { body: object };
        return { status: 200, body: { ...none.body, sources: [quietSource("gw-b")] } };
      },
      "GET /tags": () => ({ status: 200, body: { items: TAGS, next_cursor: null } }),
      "GET /import-profiles": () => ({ status: 200, body: [profile] }),
      "GET /import-profiles/units": () => ({ status: 200, body: ["°f"] }),
      "PUT /import-profiles/5": (c) => {
        profile = { ...DCS, ...(c.body as object) };
        return { status: 200, body: profile };
      },
      "POST /ingest/backfill": () => {
        previews += 1;
        return { status: 202, body: { job_id: previews, upload_id: "u", preview: true } };
      },
      "GET /jobs/1": () => ({
        status: 200,
        body: {
          ...job(1, "ingest.backfill", "succeeded"),
          result: {
            layout: "long",
            preview: true,
            rows_read: 2,
            loaded: 0,
            duplicates: 0,
            rejected: 1,
            overlap: 0,
            reconciles: true,
            rejected_by_reason: { unregistered_tag: 1 },
            unmapped_tags: { P410_PI_02: 1 },
            tags_found: 1,
            first_ts: null,
            last_ts: null,
            problems: [],
          },
        },
      }),
      "GET /jobs/2": () => ({ status: 200, body: job(2, "ingest.backfill", "running") }),
    });
    const user = wrap(<UploadDialog onClose={() => {}} />);
    await screen.findByRole("option", { name: "DCS export" });
    await user.selectOptions(screen.getByLabelText("Import profile"), "5");
    expect(screen.getByLabelText("Data source the tags belong to")).toBeDisabled();
    const csv = "Timestamp;Point;Val;Status\n01/10/2026 04:00;P410_TI_01;212,0;Good\n";
    await user.upload(screen.getByLabelText(/^File/), new File([csv], "dcs.csv"));
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText(/Read with the profile DCS export/)).toBeVisible();
    expect(screen.getByLabelText("Separator")).toHaveValue(";");
    await user.click(screen.getByRole("button", { name: "Check the file" }));
    const add = await screen.findByRole("button", { name: "Add these names to DCS export" });
    const first = calls.find((c) => c.path === "/ingest/backfill")!.body as FormData;
    expect(Object.fromEntries(first.entries())).toMatchObject({
      delimiter: ";",
      decimal: ",",
      ts_format: "%d/%m/%Y %H:%M",
      timezone: "Asia/Dubai",
      profile_id: "5",
      source: "gw-b",
    });

    await user.click(add);
    const editor = screen.getByRole("dialog", { name: "Edit import profile DCS export" });
    await user.selectOptions(
      within(editor).getByLabelText("Alias 2: registry tag"),
      "P-410.PI2.PV",
    );
    await user.click(within(editor).getByRole("button", { name: "Save profile" }));
    await waitFor(() => expect(previews).toBe(2));
    expect(calls.find((c) => c.method === "PUT")!.body).toMatchObject({
      aliases: { P410_TI_01: "P-410.TI1.PV", P410_PI_02: "P-410.PI2.PV" },
    });
  });
});
