import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { job, storedTag } from "../../test/answers";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { DEFAULT_SETTINGS, columnProblems, matchColumns } from "./profileForm";

describe("matching the columns of a history file", () => {
  it("reads them from their names", () => {
    expect(matchColumns(["Timestamp", "Tag", "Value", "Status"])).toEqual({
      layout: "long",
      ts_column: "Timestamp",
      tag_column: "Tag",
      value_column: "Value",
      quality_column: "Status",
    });
    expect(matchColumns(["time", "A", "B", "C"])).toEqual({ layout: "wide", ts_column: "time" });
  });

  it("does not use one column twice, and leaves open what the names do not say", () => {
    // Before, the quality fell back to the first column: every time was read as a quality.
    expect(matchColumns(["ts", "tag", "reading"])).toMatchObject({
      value_column: "reading",
      quality_column: "",
    });
    const open = matchColumns(["ts", "tag", "a", "b"]);
    expect(open).toMatchObject({ value_column: "", quality_column: "" });
    expect(columnProblems({ ...DEFAULT_SETTINGS, ...open })).toEqual(["Choose the value column."]);
    expect(
      columnProblems({ ...DEFAULT_SETTINGS, ...open, value_column: "a", quality_column: "a" }),
    ).toEqual(["Each column can be used once."]);
  });
});

describe("uploading history", () => {
  it("sends a file without a quality column as one with good samples", async () => {
    const routes = sessionRoutes(true);
    routes["GET /tags"] = () => ({
      status: 200,
      body: { items: [storedTag({ id: 1, source_name: "T1" })], next_cursor: null },
    });
    routes["POST /ingest/backfill"] = () => ({
      status: 202,
      body: { job_id: 1, upload_id: "a", preview: true },
    });
    routes["GET /jobs/1"] = () => ({ status: 200, body: job(1, "ingest.backfill", "running") });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/setup/history");
    await user.click((await screen.findAllByRole("button", { name: "Upload history" }))[0]!);
    const dialog = await screen.findByRole("dialog", { name: "Upload history" });
    const file = new File(["ts;tag;a;b\n2026-10-20T00:00Z;T1;1;2\n"], "h.csv");
    await user.upload(within(dialog).getByLabelText(/^File/), file);
    await user.click(within(dialog).getByRole("button", { name: "Continue" }));

    expect(await within(dialog).findByText("Choose the value column.")).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "Check the file" })).toBeDisabled();
    expect(within(dialog).getByLabelText("Quality column")).toHaveDisplayValue(
      "None: all samples are good",
    );
    await user.selectOptions(within(dialog).getByLabelText("Value column"), "b");
    await user.click(within(dialog).getByRole("button", { name: "Check the file" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const sent = calls.find((c) => c.method === "POST")!.body as FormData;
    expect(sent.get("value_column")).toBe("b");
    expect(sent.get("has_quality")).toBe("false");
    expect(sent.get("quality_column")).toBeNull();
  });
});
