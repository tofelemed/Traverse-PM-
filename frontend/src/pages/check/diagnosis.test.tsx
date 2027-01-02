import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import type { ModelDetail } from "../../api/types";
import { fakeApi } from "../../test/fakeApi";
import { DiagnosisTab } from "./AnalysisPage";

it("names a symptom without a sensor as the role catalogue does", async () => {
  fakeApi({
    "GET /roles": () => ({
      status: 200,
      body: [
        {
          code: "de_bearing_temp",
          name: "Drive-end bearing temperature",
          quantity: "temperature",
          unit: "°C",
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
        cause: null,
        largest: null,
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
              tasks: [],
              comment: "",
              updated_at: "2026-10-01T00:00:00Z",
              updated_by: null,
              retired_at: null,
            },
            score: 0,
            supported: false,
            insufficient_evidence: true,
            explained: 0,
            evaluated_weight: 0,
            total_weight: 1,
            symptoms: [
              {
                role: "de_bearing_temp",
                direction: "up",
                weight: 1,
                tag_id: null,
                source_name: null,
                z: null,
                z_ref: null,
                g: null,
                result: "not evaluated",
              },
            ],
            trend: [],
          },
        ],
      },
    }),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <DiagnosisTab model={{ id: 1 } as unknown as ModelDetail} sensors={[]} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByRole("cell", { name: "Drive-end bearing temperature" })).toBeVisible();
});
