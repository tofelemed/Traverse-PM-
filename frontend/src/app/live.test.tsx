import { act, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { assetPage } from "../test/answers";
import { ASSETS, fakeApi, sessionRoutes } from "../test/fakeApi";
import { FakeEventSource } from "../test/fakeEventSource";
import { renderApp } from "../test/renderApp";

async function signedInApp(path = "/fleet") {
  const api = fakeApi({
    ...sessionRoutes(true),
    "GET /assets/6": () => ({ status: 200, body: assetPage(ASSETS.find((a) => a.id === 6)!) }),
    "GET /assets/6/loops": () => ({ status: 200, body: { loops: [], instruments: [] } }),
  });
  const view = renderApp(path);
  await screen.findByRole("navigation", { name: "Predictive Maintenance" });
  const stream = FakeEventSource.latest();
  return { ...api, ...view, stream };
}

describe("live events (ARC §7.4, PDS §6)", () => {
  // The indicator shows only the time for a cycle scored today, so "today" is pinned to
  // the fake API's last cycle; otherwise the test depends on the day it runs.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-21T09:00:00Z"));
  });
  afterEach(() => vi.useRealTimers());

  it("opens the event stream once signed in", async () => {
    const { stream } = await signedInApp();
    expect(stream.url).toBe("/api/v1/events");
  });

  it("marks the affected reads stale, once per burst of events", async () => {
    const { stream, calls } = await signedInApp();
    act(() => stream.open());
    await waitFor(() => expect(calls.filter((c) => c.path === "/fleet/kpis")).toHaveLength(1));
    act(() => {
      for (const id of [1, 2, 3])
        stream.emit("score.updated", {
          type: "score.updated",
          model_id: id,
          ts: "2026-10-21T08:16:00Z",
        });
    });
    await waitFor(() => expect(calls.filter((c) => c.path === "/fleet/kpis")).toHaveLength(2), {
      timeout: 3000,
    });
  });

  it("reads a new alert within a second, whatever else the server is doing", async () => {
    const { stream, calls } = await signedInApp("/alerts");
    act(() => stream.open());
    const lists = () => calls.filter((c) => c.path === "/alerts").length;
    await waitFor(() => expect(lists()).toBeGreaterThan(0));
    const before = lists();
    act(() => stream.emit("alert.changed", { type: "alert.changed", state: "Normal" }));
    // a job that reports its progress all the time must not put the list off
    for (let i = 0; i < 7; i++) {
      act(() => stream.emit("job.progress", { type: "job.progress" }));
      await new Promise((done) => setTimeout(done, 200));
    }
    expect(lists()).toBeGreaterThan(before);
  });

  it("reads the maintenance again when a case closes, which may leave an entry", async () => {
    const { stream, calls } = await signedInApp("/assets/6?tab=maintenance");
    act(() => stream.open());
    const reads = () => calls.filter((c) => c.path === "/assets/6/maintenance").length;
    await waitFor(() => expect(reads()).toBeGreaterThan(0));
    const before = reads();
    act(() => stream.emit("case.changed", { type: "case.changed", case_id: 6 }));
    await waitFor(() => expect(reads()).toBeGreaterThan(before), { timeout: 3000 });
  });

  it("reads nothing while nobody sees the page, and catches up when it is seen", async () => {
    const { stream, calls } = await signedInApp();
    act(() => stream.open());
    const reads = () => calls.filter((c) => c.path === "/fleet/kpis").length;
    await waitFor(() => expect(reads()).toBe(1));
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    act(() => stream.emit("alert.changed", { type: "alert.changed", state: "Normal" }));
    await new Promise((done) => setTimeout(done, 1300));
    expect(reads()).toBe(1);
    hidden.mockReturnValue(false);
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    await waitFor(() => expect(reads()).toBe(2));
    hidden.mockRestore();
  });

  it("announces a new alert to screen readers", async () => {
    const { stream } = await signedInApp();
    act(() => stream.open());
    act(() =>
      stream.emit("alert.changed", {
        type: "alert.changed",
        alert_id: 9,
        model_id: 3,
        state: "Active-Unacknowledged",
        severity: "Alert",
        priority: "P1",
      }),
    );
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("New Alert alert, priority P1"),
    );
  });

  it("reads everything again after a reconnect", async () => {
    const { stream, calls } = await signedInApp();
    act(() => stream.open());
    await waitFor(() => expect(calls.filter((c) => c.path === "/fleet/kpis")).toHaveLength(1));
    act(() => stream.drop());
    act(() => stream.open());
    await waitFor(() => expect(calls.filter((c) => c.path === "/fleet/kpis")).toHaveLength(2));
  });

  it("goes to sign-in when the stream says the session ended", async () => {
    const { stream, router } = await signedInApp("/alerts");
    act(() => stream.open());
    act(() => stream.emit("session.ended", { type: "session.ended" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/sign-in"));
    expect(stream.readyState).toBe(FakeEventSource.CLOSED);
  });
});
