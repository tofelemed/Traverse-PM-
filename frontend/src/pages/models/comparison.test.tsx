import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { fakeApi } from "../../test/fakeApi";
import { ComparisonPanel } from "./Comparison";

const reading = (found: number, lead: number | null, rate: number) => ({
  found,
  median_lead_h: lead,
  false_per_model_week: rate,
  lead_h: [lead],
});
const run = (id: number, found: number) => ({
  id,
  created_at: `2026-12-0${id}T08:00:00Z`,
  start: "2026-11-01T00:00:00Z",
  end: "2026-11-30T00:00:00Z",
  models: 10,
  fault_count: 7,
  target_false_per_model_week: 0.5,
  faults: ["Bearing wear"],
  candidates: [
    {
      algorithm: "aakr",
      label: "aakr",
      nrmse: 0.02,
      di_only: reading(1, 100, 0),
      with_sensor_rules: reading(found, 151.2, 0.7),
      equal_false: reading(6, 30, 0.5),
    },
    {
      algorithm: "pca",
      label: "pca (variance=0.99)",
      nrmse: 0.03,
      di_only: reading(1, 100, 0),
      with_sensor_rules: reading(0, null, 0.4),
      equal_false: null,
    },
  ],
});

function wrap(body: unknown) {
  fakeApi({ "GET /models/1/comparisons": () => ({ status: 200, body }) });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ComparisonPanel modelId={1} algorithm="aakr" />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

describe("algorithm comparison", () => {
  it("shows what each algorithm found, newest run first", async () => {
    const user = wrap([run(2, 7), run(1, 5)]);
    const totals = await screen.findByRole("table", { name: "Algorithm comparison" });
    const aakr = within(totals).getByRole("row", { name: /^AAKR/ });
    expect(aakr).toHaveTextContent("This version7 of 76.3 days0.76 of 730 h");
    const pca = within(totals).getByRole("row", { name: /^PCA \(variance=0.99\)/ });
    expect(pca).toHaveTextContent("0 of 7—0.4Target not met at any limit");
    const faults = screen.getByRole("row", { name: /Bearing wear/ });
    expect(faults).toHaveTextContent("Bearing wear6.3 daysMissed");

    await user.selectOptions(screen.getByLabelText("Run of"), "1");
    expect(within(totals).getByRole("row", { name: /^AAKR/ })).toHaveTextContent("5 of 7");
  });

  it("says how to get a comparison when there is none", async () => {
    wrap([]);
    expect(await screen.findByText(/No comparison covers this model yet/)).toBeVisible();
  });
});
