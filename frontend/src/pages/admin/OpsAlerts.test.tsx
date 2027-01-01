import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import { fakeApi } from "../../test/fakeApi";
import { OpsAlerts } from "./OpsAlerts";

it("says so when the operational alerts cannot be read", async () => {
  fakeApi({
    "GET /ops/alerts": () => ({ status: 503, body: { title: "Database unavailable" } }),
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <OpsAlerts />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/Operational alerts not available/)).toBeInTheDocument();
});
