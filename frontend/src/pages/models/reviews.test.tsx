import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { Alert } from "../../api/types";
import { asRole, ALERTS, fakeApi } from "../../test/fakeApi";
import { ShelveDialog } from "../alerts/AlertDialogs";
import { AssetMenu } from "../asset/AssetMenu";
import { ReviewsPanel } from "./Reviews";

const K101 = { id: 6, code: "K-101", name: "Syngas compressor K-101", level: "equipment" };

const OPEN = {
  id: 4,
  model_id: 1,
  tag_id: null,
  asset_code: "K-101",
  model_name: "main",
  tag: null,
  action: "limits",
  source: "case",
  case_id: 7,
  alert_id: null,
  reason: "Case C-0007 (Thrust pad) was closed as a false alert. Review the alert limits.",
  requested_at: "2026-11-20T10:00:00Z",
  requested_by: "ana",
  resolved_at: null,
  resolved_by: null,
  resolution: null,
};

function wrap(ui: React.ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={createMemoryRouter([{ path: "/", element: ui }])} />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

const me = (role: string) => () => ({
  status: 200,
  body: { user: asRole(role), csrf_token: "c" },
});

describe("model review requests", () => {
  it("lets a model engineer close a request with what was done", async () => {
    let resolved = false;
    const { calls } = fakeApi({
      "GET /auth/me": me("model_engineer"),
      "GET /model-reviews": () => ({
        status: 200,
        body: resolved ? [] : [OPEN],
      }),
      "POST /model-reviews/4/resolve": () => {
        resolved = true;
        return { status: 200, body: { ...OPEN, resolved_at: "2026-11-21T09:00:00Z" } };
      },
    });
    const user = wrap(<ReviewsPanel modelId={1} />);
    const row = (await screen.findByText(OPEN.reason)).closest("tr")!;
    expect(within(row).getByText("Review alert limits")).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "C-0007" })).toHaveAttribute("href", "/cases/7");
    await user.click(within(row).getByRole("button", { name: "Close request" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Close request" }));
    expect(within(dialog).getByText("Say what was done.")).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText(/What was done/), "Warning raised to 18 %");
    await user.click(within(dialog).getByRole("button", { name: "Close request" }));
    expect(await screen.findByText("No open review requests.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/model-reviews/4/resolve")!.body).toEqual({
      resolution: "Warning raised to 18 %",
    });
  });

  it("shows analysts the requests but not the close action", async () => {
    fakeApi({
      "GET /auth/me": me("analyst"),
      "GET /model-reviews": () => ({ status: 200, body: [OPEN] }),
    });
    wrap(<ReviewsPanel modelId={1} />);
    await screen.findByText(OPEN.reason);
    expect(screen.queryByRole("button", { name: "Close request" })).not.toBeInTheDocument();
  });

  it("lets an analyst ask for a review with a reason", async () => {
    const { calls } = fakeApi({
      "GET /auth/me": me("analyst"),
      "POST /models/1/reviews": () => ({ status: 201, body: { ...OPEN, source: "user" } }),
    });
    const user = wrap(<AssetMenu modelId={1} place={K101} />);
    await user.click(await screen.findByRole("button", { name: "Actions for K-101" }));
    await user.click(await screen.findByRole("menuitem", { name: "Request a model review" }));
    await user.selectOptions(screen.getByLabelText("What to do"), "retrain");
    await user.type(screen.getByLabelText("Reason (required)"), "Night turndown not in training");
    await user.click(screen.getByRole("button", { name: "Send request" }));
    expect(calls.find((c) => c.path === "/models/1/reviews")!.body).toEqual({
      reason: "Night turndown not in training",
      action: "retrain",
    });
  });

  it("is not offered to viewers", async () => {
    fakeApi({ "GET /auth/me": me("viewer") });
    wrap(<AssetMenu modelId={1} place={K101} />);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole("button", { name: "Actions for K-101" })).not.toBeInTheDocument();
  });

  it("asks for a retrain when an alert is shelved for an unseen operating condition", async () => {
    const { calls } = fakeApi({
      "GET /alerts/settings": () => ({ status: 200, body: { max_shelve_days: 7 } }),
      "POST /alerts/shelve": () => ({ status: 200, body: [] }),
    });
    const user = wrap(<ShelveDialog alerts={[ALERTS[0] as unknown as Alert]} onClose={() => {}} />);
    await user.type(screen.getByLabelText("Reason (required)"), "Night turndown");
    await user.click(screen.getByRole("checkbox", { name: /not trained on/ }));
    await user.click(screen.getByRole("button", { name: "Shelve" }));
    expect(calls.find((c) => c.path === "/alerts/shelve")!.body).toMatchObject({
      reason: "Night turndown",
      request_review: true,
    });
  });
});
