import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { createQueryClient } from "../app/queryClient";
import { fakeApi } from "../test/fakeApi";
import { ModeCoverage } from "./ModeCoverage";

const mode = {
  mode_id: 1,
  name: "Bearing wear",
  detection: "possible",
  measured: 0.25,
  not_measured: [
    { role: "bearing_vibration", name: "Bearing vibration", source_name: "P205.VI2051.PV" },
    { role: "oil_temp", name: "Oil temperature", source_name: null },
  ],
  extras: [],
  same_as: ["Overheating"],
};

function show(modes: unknown[]) {
  const api = fakeApi({
    "GET /library/coverage": () => ({ status: 200, body: { asset_type: "pump", modes } }),
  });
  const view = render(
    <QueryClientProvider client={createQueryClient()}>
      <ModeCoverage asset="P-205" tagIds={[9, 4]} />
    </QueryClientProvider>,
  );
  return { ...api, ...view };
}

it("says what the sensors can detect, what is missing and the tag that would help", async () => {
  const { calls } = show([
    mode,
    { ...mode, mode_id: 2, name: "Surge", detection: "none", not_measured: [], same_as: [] },
  ]);
  const wear = (await screen.findByText("Bearing wear")).closest("tr")!;
  expect(wear).toHaveTextContent("Possible only");
  expect(wear).toHaveTextContent("Bearing vibration (VI-2051 not used), Oil temperature");
  expect(wear).toHaveTextContent("Overheating");
  expect(screen.getByText("Surge").closest("tr")).toHaveTextContent("Not detected");
  expect(calls[0]!.query.getAll("tag_id")).toEqual(["4", "9"]);
});

it("marks the sensors that would only sharpen a mode as optional", async () => {
  const band = { role: "bearing_band", name: "Bearing band", source_name: null };
  const oil = { role: "oil_temp", name: "Oil temperature", source_name: null };
  show([
    { ...mode, detection: "confirmed", not_measured: [], extras: [band], same_as: [] },
    { ...mode, mode_id: 2, name: "Overheating", not_measured: [oil], same_as: [] },
  ]);
  const row = async (name: string) => (await screen.findByText(name)).closest("tr")!;
  const cell = async (name: string) => (await row(name)).cells[2]!.textContent;
  expect(await cell("Bearing wear")).toBe("Optional: Bearing band");
  expect(await cell("Overheating")).toBe("Oil temperature");
});

it("shows nothing for equipment without failure modes", async () => {
  const { container, calls } = show([]);
  await expect.poll(() => calls.length).toBe(1);
  await expect.poll(() => container.textContent).toBe("");
});
