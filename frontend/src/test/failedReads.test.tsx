import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { sessionEnded } from "../api/client";
import { NAV } from "../app/screens";
import { browser } from "../app/reload";
import { fakeApi, sessionRoutes } from "./fakeApi";
import { FakeEventSource } from "./fakeEventSource";
import { renderApp } from "./renderApp";

const PAGES = NAV.flatMap((group) => group.links.map((link) => [link.label, link.to] as const));
const SESSION = ["GET /auth/me", "GET /plant/time-zone"];

/** The quiet plant, whose reads can be made to fail and to work again. */
function plant() {
  const routes = sessionRoutes(true);
  const state: { failing: "error" | "cut" | null } = { failing: null };
  for (const [name, handler] of Object.entries(routes)) {
    if (!name.startsWith("GET ") || SESSION.includes(name)) continue;
    routes[name] = (call) => {
      if (state.failing === "cut") return "cut";
      if (state.failing === "error")
        return { status: 500, body: { title: "Internal error", status: 500 } };
      return handler(call);
    };
  }
  return { ...fakeApi(routes), state, routes };
}

describe("a page whose data cannot be read", () => {
  it.each(PAGES)("%s says so, shows no zero, and recovers", async (_label, path) => {
    const { state } = plant();
    state.failing = "error";
    const user = userEvent.setup();
    renderApp(path);
    const main = await screen.findByRole("main");
    await within(main).findAllByText("The data could not be read.");
    expect(main.textContent.match(/.{0,20}(^|[^\d.,:-])0(?![\d.,:])/g)).toBeNull();
    expect(main.textContent).not.toMatch(/\bNo (open |active )?(alerts|cases|models|equipment)\b/);

    state.failing = null;
    // One read at a time where a part of the page waits for another.
    for (let i = 0; i < 4; i++) {
      const again = within(main).queryAllByRole("button", { name: "Try again" })[0];
      if (again) await user.click(again);
      await act(() => new Promise((done) => setTimeout(done, 20)));
    }
    expect(within(main).queryByText("The data could not be read.")).not.toBeInTheDocument();
  });
});

describe("a page that was read before", () => {
  it("keeps its figures when the connection is lost, and says from when they are", async () => {
    const { state } = plant();
    const user = userEvent.setup();
    const { client } = renderApp("/alerts");
    const main = await screen.findByRole("main");
    const table = await within(main).findByRole("table");
    const rows = within(table).getAllByRole("row").length;

    state.failing = "cut";
    await act(() => client.invalidateQueries({ queryKey: ["alerts"] }));
    expect(await within(main).findByText("Connection to the server lost.")).toBeVisible();
    expect(main).toHaveTextContent(/What you see is from \d\d \w{3} \d\d:\d\d\./);
    expect(within(table).getAllByRole("row")).toHaveLength(rows);

    state.failing = null;
    await user.click(within(main).getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(within(main).queryByText("Connection to the server lost.")).not.toBeInTheDocument(),
    );
  });
});

describe("live updates that stop", () => {
  afterEach(() => vi.useRealTimers());

  async function live() {
    const api = plant();
    renderApp("/fleet");
    await screen.findByRole("navigation", { name: "Predictive Maintenance" });
    const stream = FakeEventSource.latest();
    const reads = () => api.calls.filter((c) => c.path === "/fleet/kpis").length;
    await waitFor(() => expect(reads()).toBe(1));
    vi.useFakeTimers();
    act(() => stream.open());
    return { stream, reads };
  }

  it("reads the figures every 30 seconds while the stream is down", async () => {
    const { stream, reads } = await live();
    act(() => stream.drop());
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(reads()).toBe(2);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(reads()).toBe(3);
    act(() => stream.open()); // back: everything once more, and no more polling
    await act(() => vi.advanceTimersByTimeAsync(40_000));
    expect(reads()).toBe(4);
  });

  it("opens a new stream after 45 seconds without a sign of life", async () => {
    const { stream } = await live();
    await act(() => vi.advanceTimersByTimeAsync(40_000));
    act(() => stream.emit("ping", { type: "ping" }));
    await act(() => vi.advanceTimersByTimeAsync(40_000));
    expect(FakeEventSource.latest()).toBe(stream);
    await act(() => vi.advanceTimersByTimeAsync(6_000));
    expect(stream.readyState).toBe(FakeEventSource.CLOSED);
    expect(FakeEventSource.latest()).not.toBe(stream);
  });
});

describe("a session that ends", () => {
  afterEach(() => sessionEnded.set(false));

  it("asks for the password and keeps what was typed", async () => {
    const { routes, calls } = plant();
    let signedIn = true;
    routes["PUT /notifications/subscriptions"] = () => ({
      status: 401,
      body: { title: "Not signed in" },
    });
    routes["POST /auth/password"] = () =>
      signedIn ? { status: 204 } : { status: 401, body: { status: 401, title: "Unauthorized" } };
    routes["POST /auth/login"] = (call) => {
      if ((call.body as { password: string }).password !== "right")
        return { status: 401, body: { title: "Sign-in failed", code: "invalid_credentials" } };
      signedIn = true;
      return routes["GET /auth/me"]!(call);
    };
    const user = userEvent.setup();
    const { router } = renderApp("/alerts");
    await user.click(await screen.findByRole("button", { name: /Administrator/ }));
    await user.click(await screen.findByRole("menuitem", { name: /Change password/ }));
    const form = await screen.findByRole("dialog");
    await user.type(within(form).getByLabelText(/Current password/), "old-password");
    for (const field of within(form).getAllByLabelText(/new password/i))
      await user.type(field, "a-long-new-password");

    signedIn = false;
    await user.click(within(form).getByRole("button", { name: /Change password/ }));
    const ended = await screen.findByRole("dialog", { name: "Your session has ended" });
    await user.type(within(ended).getByLabelText("Password of admin"), "wrong");
    await user.click(within(ended).getByRole("button", { name: "Sign in" }));
    expect(await within(ended).findByText("Sign-in failed. Check your password.")).toBeVisible();
    await user.type(within(ended).getByLabelText("Password of admin"), "right");
    await user.click(within(ended).getByRole("button", { name: "Sign in" }));
    await waitFor(() =>
      expect(screen.queryByText("Your session has ended")).not.toBeInTheDocument(),
    );
    expect(router.state.location.pathname).toBe("/alerts");
    expect(within(form).getByLabelText(/Current password/)).toHaveValue("old-password");
    expect(calls.filter((c) => c.path === "/auth/login")).toHaveLength(2);
  });
});

describe("a page that fails to open", () => {
  it("keeps the menu, and reloads by itself only once after an upgrade", async () => {
    sessionStorage.clear();
    const reload = vi.spyOn(browser, "reload").mockImplementation(() => undefined);
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { routes } = plant();
    // An answer the page cannot draw stands for any error while drawing.
    routes["GET /cases"] = () => ({ status: 200, body: {}, wrongOnPurpose: true });
    renderApp("/cases");
    expect(await screen.findByText("This page could not be opened")).toBeVisible();
    expect(screen.getByRole("navigation", { name: "Predictive Maintenance" })).toBeVisible();
    expect(reload).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledTimes(1);
    vi.restoreAllMocks();
  });
});
