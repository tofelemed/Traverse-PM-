import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { User } from "../../api/auth";
import { NO_BROKER } from "../../test/answers";
import { ADMIN, asRole, ASSETS, type Call, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { TREE as SCOPE_TREE } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { changedFields, overridesOf, passwordProblems, ruleForm, ruleProblems } from "./adminModel";
import { ageText } from "./ingestionModel";

const ENGINEER = {
  ...asRole("model_engineer"),
  id: 2,
  username: "eng",
};

function asUser(user: Omit<typeof ADMIN, "email"> & { email: string | null }) {
  const routes = sessionRoutes(true);
  routes["GET /auth/me"] = () => ({ status: 200, body: { user, csrf_token: "c" } });
  return routes;
}

describe("administration rules", () => {
  it("checks passwords as the server does", () => {
    expect(passwordProblems("vera", "short")).toEqual([
      "The password needs at least 12 characters",
    ]);
    expect(passwordProblems("vera", "my-name-is-vera!")).toEqual([
      "The password may not contain the username",
    ]);
    expect(passwordProblems("vera", "correct horse battery")).toEqual([]);
  });

  it("keeps only the rule parameters this scope overrides", () => {
    const form = ruleForm({ spike_pct: 10, flatline: false });
    expect(form.spike_pct).toBe("10");
    expect(form.stale_factor).toBe("");
    expect("stale" in form).toBe(false); // always on (PHI-001 §15)
    expect(overridesOf({ ...form, stale_factor: "4" })).toEqual({
      spike_pct: 10,
      flatline: false,
      stale_factor: 4,
    });
    expect(ruleProblems({ ...form, spike_pct: "-1" })).toEqual([
      "Spike above must be a number above 0",
    ]);
  });

  it("lists the fields an audited change touched", () => {
    expect(
      changedFields({
        id: 1,
        ts: "",
        user_id: 1,
        actor_type: "user",
        entity: "tag",
        entity_id: "3",
        name: "TI1012",
        action: "update",
        before: { unit: "C", range_hi: 100 },
        after: { unit: "°C", range_hi: 100 },
        ip: null,
      }),
    ).toEqual(["unit"]);
  });
});

describe("SCR-14 administration", () => {
  it("adds a user with a role limited to part of the hierarchy", async () => {
    const routes = asUser(ADMIN);
    routes["GET /users"] = () => ({ status: 200, body: [] });
    routes["POST /users"] = (call) => {
      const { username, display_name, email, roles } = call.body as User;
      const account = { active: true, last_login_at: null, locked_until: null };
      return { status: 201, body: { id: 9, username, display_name, email, roles, ...account } };
    };
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/system/users");

    await user.click(await screen.findByRole("button", { name: "Add user" }));
    const form = await screen.findByRole("dialog", { name: "Add user" });
    await user.type(within(form).getByLabelText("Name"), "vera");
    await user.type(within(form).getByLabelText("User name"), "vera");
    await user.type(within(form).getByLabelText(/Temporary password/), "vera-password-1");
    await user.click(within(form).getByRole("button", { name: "Add user" }));
    expect(
      await within(form).findByText("The password may not contain the username"),
    ).toBeInTheDocument();
    await user.clear(within(form).getByLabelText(/Temporary password/));
    await user.type(within(form).getByLabelText(/Temporary password/), "correct horse battery");
    await user.selectOptions(within(form).getByLabelText("Role"), "analyst");
    await user.selectOptions(within(form).getByLabelText("Scope"), "5");
    await user.click(within(form).getByRole("button", { name: "Add user" }));
    await waitFor(() =>
      expect(calls.find((c: Call) => c.method === "POST" && c.path === "/users")?.body).toEqual({
        username: "vera",
        display_name: "vera",
        email: null,
        password: "correct horse battery",
        roles: [{ role: "analyst", scope_asset_id: 5 }],
      }),
    );
  });

  it("offers no one to deactivate the own account", async () => {
    const account = (id: number, display_name: string) => ({
      id,
      username: display_name.toLowerCase(),
      display_name,
      email: null,
      roles: [{ role: "operator", scope_asset_id: null }],
      active: true,
      last_login_at: null,
      locked_until: null,
    });
    const routes = asUser(ADMIN);
    const users = [account(ADMIN.id, "Ada"), account(9, "Vera")];
    routes["GET /users"] = () => ({ status: 200, body: users });
    fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/admin?tab=users");
    await user.click(await screen.findByRole("button", { name: /Vera/ }));
    expect(await screen.findByRole("menuitem", { name: "Deactivate" })).toBeVisible();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: /Ada/ }));
    expect(await screen.findByRole("menuitem", { name: "Edit" })).toBeVisible();
    expect(screen.queryByRole("menuitem", { name: "Deactivate" })).toBeNull();
  });

  it("names the records of the audit log, and keeps its filters in the address", async () => {
    const entry = (id: number, entity: string, entity_id: string, name: string) => ({
      id,
      ts: "2026-10-21T08:00:00Z",
      user_id: 1,
      actor_type: "user",
      entity,
      entity_id,
      name,
      action: "update",
      before: null,
      after: { priority: "P2" },
      ip: null,
    });
    const routes = asUser(ADMIN);
    routes["GET /audit/entities"] = () => ({ status: 200, body: ["case", "asset"] });
    routes["GET /audit"] = () => ({
      status: 200,
      body: {
        items: [entry(2, "case", "10", "C-0010"), entry(1, "asset", "28", "P-104A")],
        next_cursor: null,
      },
    });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    const { router } = renderApp("/admin?tab=audit&id=C-0010");
    const search = await screen.findByRole("searchbox", { name: "Record ID" });
    expect(search).toHaveValue("C-0010");
    const asked = () => calls.filter((c: Call) => c.path === "/audit").at(-1)!.query;
    await waitFor(() => expect(asked().get("entity_id")).toBe("10"));
    await user.click(await screen.findByRole("button", { name: "P-104A" }));
    await waitFor(() => expect(asked().get("entity_id")).toBe("28"));
    expect(router.state.location.search).toBe("?tab=audit&id=28&entity=asset");
  });

  it("shows a new API key once, then only its prefix", async () => {
    const routes = asUser(ADMIN);
    let keys: object[] = [];
    routes["GET /api-keys"] = () => ({ status: 200, body: keys });
    routes["POST /api-keys"] = () => {
      keys = [
        {
          id: 1,
          prefix: "abc123",
          name: "gateway A",
          scope: "ingest",
          created_at: "2026-10-22T08:00:00Z",
          revoked_at: null,
          last_used_at: null,
          sources: null,
        },
      ];
      return { status: 201, body: { id: 1, key: "pmp_abc123_secret", prefix: "abc123" } };
    };
    fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/system/users?tab=keys");

    await user.click(await screen.findByRole("button", { name: "Issue a key" }));
    const dialog = await screen.findByRole("dialog", { name: "Issue an API key" });
    await user.type(within(dialog).getByLabelText("Name"), "gateway A");
    await user.click(within(dialog).getByRole("button", { name: "Issue key" }));
    expect(await screen.findByLabelText("API key")).toHaveValue("pmp_abc123_secret");
    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByDisplayValue("pmp_abc123_secret")).not.toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "API keys" });
    expect(within(table).getByText("abc123…")).toBeInTheDocument();
    expect(within(table).queryByText(/secret/)).not.toBeInTheDocument();
  });

  describe("gateway sources of an API key", () => {
    const key = {
      id: 7,
      prefix: "abc123",
      name: "gateway A",
      scope: "ingest",
      created_at: "2026-10-22T08:00:00Z",
      revoked_at: null,
      last_used_at: null,
      sources: null,
    };
    function keysPage() {
      const routes = asUser(ADMIN);
      const reader = { ...key, id: 8, name: "DCS", scope: "results-read" };
      routes["GET /api-keys"] = () => ({ status: 200, body: [key, reader] });
      routes["GET /gateway-sources"] = () => ({
        status: 200,
        body: ["gw-1", "gw-2"].map((code) => ({ code, name: code, description: "", tags: 1 })),
      });
      routes["POST /api-keys"] = () => ({
        status: 201,
        body: { id: 9, key: "pmp_x_y", prefix: "x" },
      });
      routes["PATCH /api-keys/7"] = (call) => ({
        status: 200,
        body: { ...key, ...(call.body as object) },
      });
      const { calls } = fakeApi(routes);
      renderApp("/system/users?tab=keys");
      return calls;
    }
    const sent = (calls: Call[], method: string) => calls.find((c) => c.method === method)?.body;

    it("are chosen when it is issued", async () => {
      const calls = keysPage();
      const user = userEvent.setup();
      await user.click(await screen.findByRole("button", { name: "Issue a key" }));
      const issue = await screen.findByRole("dialog", { name: "Issue an API key" });
      await user.type(within(issue).getByLabelText("Name"), "B");
      await user.click(within(issue).getByRole("button", { name: /Gateway sources/ }));
      await user.click(await screen.findByRole("checkbox", { name: "All sources" }));
      expect(within(issue).getByText("Issue key")).toBeDisabled();
      await user.click(screen.getByRole("checkbox", { name: "gw-2" }));
      await user.click(within(issue).getByText("Issue key"));
      await screen.findByRole("dialog", { name: "Key shown once" });
      expect(sent(calls, "POST")).toEqual({ name: "B", scope: "ingest", sources: ["gw-2"] });
    });

    it("are shown in the list and can be changed", async () => {
      const calls = keysPage();
      const user = userEvent.setup();
      const row = await screen.findByRole("row", { name: /gateway A/ });
      expect(row).toHaveTextContent("All sources");
      expect(screen.getByRole("row", { name: /DCS/ })).not.toHaveTextContent("All sources");
      await user.click(screen.getByRole("button", { name: "Actions for gateway A" }));
      await user.click(await screen.findByRole("menuitem", { name: "Change sources" }));
      const change = await screen.findByRole("dialog", { name: "Sources of gateway A" });
      await user.click(within(change).getByRole("button", { name: /Gateway sources/ }));
      await user.click(await screen.findByRole("checkbox", { name: "gw-1" }));
      await user.click(within(change).getByText("Save"));
      await waitFor(() => expect(sent(calls, "PATCH")).toEqual({ sources: ["gw-1"] }));
    });
  });

  it("previews a data-quality change and asks to confirm when a tag would lose over 20 %", async () => {
    const routes = asUser(ENGINEER);
    routes["GET /dq/rules"] = () => ({
      status: 200,
      body: {
        scope: "global",
        version: 0,
        overrides: {},
        comment: "",
        created_at: null,
        defaults: { spike: true, spike_pct: 25 },
      },
    });
    const preview = {
      scope: "global",
      start: "2026-10-21T08:00:00Z",
      end: "2026-10-22T08:00:00Z",
      excluded_share: 0.05,
      excluded_share_now: 0.01,
      warning: true,
      tags: [
        {
          tag_id: 1,
          source_name: "K101.TI1012.PV",
          asset_code: "K-101",
          cycles: 100,
          excluded: 30,
          excluded_share: 0.3,
          by_rule: { spike: 30 },
        },
      ],
    };
    routes["POST /dq/rules/preview"] = () => ({ status: 200, body: preview });
    routes["PUT /dq/rules"] = (call) => {
      const { scope, overrides } = call.body as { scope: string; overrides: object };
      const made = { version: 1, comment: "", created_at: "2026-10-22T08:00:00Z", defaults: {} };
      return { status: 200, body: { rules: { scope, overrides, ...made }, preview } };
    };
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/setup/data-quality");

    await user.type(await screen.findByLabelText("Spike above"), "5");
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled(); // preview first
    await user.click(screen.getByRole("button", { name: "Preview" }));
    const table = await screen.findByRole("table", { name: "Tags most affected" });
    expect(within(table).getByText("Spike 30")).toBeInTheDocument();
    expect(save).toBeDisabled();
    await user.click(screen.getByLabelText("Save anyway"));
    await user.click(save);
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({
        scope: "global",
        overrides: { spike_pct: 5 },
        confirm: true,
      }),
    );
  });
});

describe("notifications", () => {
  const EVENTS = [
    { value: "alert_raised", label: "Alert raised" },
    { value: "alert_escalated", label: "Alert escalated to Alert" },
    { value: "case_assigned", label: "Case assigned to me" },
    { value: "case_overdue", label: "My case overdue" },
    { value: "model_review", label: "False alert to review (model engineers)" },
    { value: "source_stale", label: "Data source stale (administrators)" },
  ];

  it("lets any user subscribe to their own e-mail notifications", async () => {
    const analyst = {
      ...asRole("analyst"),
      email: "ana@plant.test",
    };
    const routes = asUser(analyst);
    let subs: object[] = [];
    routes["GET /notifications/events"] = () => ({ status: 200, body: EVENTS });
    routes["GET /notifications/subscriptions"] = () => ({ status: 200, body: subs });
    routes["GET /assets"] = (call) =>
      call.query.get("tree") === "true"
        ? { status: 200, body: SCOPE_TREE }
        : { status: 200, body: { items: ASSETS, next_cursor: null } };
    routes["POST /notifications/subscriptions"] = (call) => {
      subs = [
        {
          id: 1,
          scope_code: "K-101",
          channel: "email",
          created_at: "2026-10-28T00:00:00Z",
          updated_at: "2026-10-28T00:00:00Z",
          ...(call.body as object),
        },
      ];
      return { status: 201, body: subs[0] };
    };
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    routes["GET /notifications/preferences"] = () => ({
      status: 200,
      body: {
        quiet_start: null,
        quiet_end: null,
        per_alert_minutes: 30,
        time_zone: "Asia/Dubai",
        digest_hour: 7,
      },
    });
    renderApp("/system/notifications");

    expect(await screen.findByText(/No subscriptions/)).toBeInTheDocument();
    expect(screen.getByText(/Sent to ana@plant.test/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add a subscription" }));
    const form = await screen.findByRole("dialog", { name: "Add a subscription" });
    // model engineers' and administrators' events are not offered to an analyst
    expect(within(form).queryByLabelText(/False alert to review/)).toBeNull();
    expect(within(form).queryByLabelText(/Data source stale/)).toBeNull();
    await user.selectOptions(within(form).getByLabelText("Lowest priority"), "P1");
    await user.click(within(form).getByLabelText("Case assigned to me"));
    await user.click(within(form).getByRole("button", { name: "Add subscription" }));
    await waitFor(() =>
      expect(calls.find((c: Call) => c.method === "POST")?.body).toEqual({
        scope_asset_id: null,
        min_priority: "P1",
        events: ["alert_raised", "alert_escalated", "case_assigned"],
        enabled: true,
        delivery: "immediate",
      }),
    );
    expect(
      await screen.findByText("Alert raised, Alert escalated to Alert, Case assigned to me"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Notification log/ })).toBeNull();
  });

  it("shows administrators the delivery log and sends a test e-mail", async () => {
    const routes = asUser(ADMIN);
    routes["GET /notifications/log"] = () => ({
      status: 200,
      body: [
        {
          id: 3,
          user_id: 2,
          event: "alert_raised",
          alert_id: 1,
          case_id: null,
          recipient: "ana@plant.test",
          subject: "[PMP] P1 Alert raised · K-101 · DI",
          status: "failed",
          attempts: 6,
          next_attempt_at: null,
          last_error: "ConnectionRefusedError: relay down",
          summary_id: null,
          created_at: "2026-10-28T08:00:00Z",
          sent_at: null,
        },
      ],
    });
    routes["POST /notifications/test"] = () => ({ status: 204, body: null });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/admin?tab=notification-log");

    const table = await screen.findByRole("table", { name: "Notifications, newest first" });
    expect(within(table).getByText("ConnectionRefusedError: relay down")).toBeInTheDocument();
    expect(within(table).getByText("Failed")).toBeInTheDocument();
    await user.type(screen.getByLabelText("To"), "ops@plant.test");
    await user.click(screen.getByRole("button", { name: "Send test e-mail" }));
    expect(await screen.findByText("Sent to ops@plant.test.")).toBeInTheDocument();
    expect(calls.find((c: Call) => c.path === "/notifications/test")?.body).toEqual({
      to: "ops@plant.test",
    });
  });
});

describe("ingestion health (FR-ING-07)", () => {
  it("draws the first tags of thousands, and searches them all", async () => {
    const routes = asUser(ADMIN);
    const tags = Array.from({ length: 450 }, (_, i) => ({
      tag_id: i,
      source: "gw-1",
      source_name: `T${String(i).padStart(4, "0")}`,
      asset_code: "K-101",
      interval_s: 60,
      last_sample_ts: "2026-10-29T11:57:00Z",
      stale: false,
    }));
    const health = (await import("../../test/fakeApi")).QUIET["GET /ingest/health"]!;
    routes["GET /ingest/health"] = (call) => {
      const { body } = health(call) as { body: object };
      return { status: 200, body: { ...body, tags } };
    };
    fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/system/ingestion");
    const table = await screen.findByRole("table", { name: "Tags and their newest sample" });
    expect(within(table).getAllByRole("row")).toHaveLength(201);
    expect(screen.getByText("200 of 450")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(within(table).getAllByRole("row")).toHaveLength(401);
    await user.type(screen.getByRole("searchbox", { name: "Tag or asset" }), "T0449");
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("says how long ago, from the server clock", () => {
    const now = "2026-10-29T12:00:00Z";
    expect(ageText(null, now)).toBe("never");
    expect(ageText("2026-10-29T11:59:15Z", now)).toBe("45 s ago");
    expect(ageText("2026-10-29T11:57:00Z", now)).toBe("3 min ago");
    expect(ageText("2026-10-29T09:55:00Z", now)).toBe("2 h 5 min ago");
  });

  it("warns administrators of a stale source and clock skew, tag by tag", async () => {
    const routes = asUser(ADMIN);
    const source = {
      accepted_total: 1200,
      rejected_total: 3,
      per_minute: 4,
      interval_s: 60,
      tags: 2,
      stale_after_s: 120,
    };
    routes["GET /ingest/health"] = () => ({
      status: 200,
      body: {
        checked_at: "2026-10-29T12:00:00Z",
        broker: {
          configured: true,
          url: "mqtts://broker.test:8883",
          topic: "pmp/v1/+/samples",
          connected: true,
          last_message_at: "2026-10-29T11:59:00Z",
          last_error: null,
          updated_at: "2026-10-29T11:59:00Z",
        },
        results: NO_BROKER,
        topic_prefix: "pmp/v1",
        accepted_24h: 2385,
        rejected_24h: 2,
        sources: [
          {
            ...source,
            source: "gw-1",
            last_received_at: "2026-10-29T11:57:00Z",
            last_sample_ts: "2026-10-29T11:57:00Z",
            stale: true,
            skew_s: 0,
            skewed: false,
          },
          {
            ...source,
            source: "gw-2",
            last_received_at: "2026-10-29T11:59:50Z",
            last_sample_ts: "2026-10-29T11:58:20Z",
            stale: false,
            skew_s: 90,
            skewed: true,
          },
        ],
        tags: [
          {
            tag_id: 1,
            source: "gw-1",
            source_name: "K101.TT01",
            asset_code: "K-101",
            interval_s: 60,
            last_sample_ts: "2026-10-29T11:57:00Z",
            stale: true,
          },
          {
            tag_id: 2,
            source: "gw-2",
            source_name: "P104.FT01",
            asset_code: "P-104A",
            interval_s: 60,
            last_sample_ts: "2026-10-29T11:58:20Z",
            stale: false,
          },
        ],
      },
    });
    fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/system/ingestion");

    const sources = await screen.findByRole("table", { name: "Gateway sources" });
    const gw1 = within(sources).getByRole("row", { name: /gw-1/ });
    expect(within(gw1).getByText("Stale")).toBeInTheDocument();
    expect(within(gw1).getByText("3 min ago")).toBeInTheDocument();
    const gw2 = within(sources).getByRole("row", { name: /gw-2/ });
    expect(within(gw2).getByText("Receiving, clock skew")).toBeInTheDocument();
    expect(within(gw2).getByText("+90 s")).toBeInTheDocument();

    const tags = screen.getByRole("table", { name: "Tags and their newest sample" });
    expect(within(tags).getAllByRole("row")).toHaveLength(3);
    await user.click(screen.getByLabelText("Stale only"));
    expect(within(tags).getAllByRole("row")).toHaveLength(2);
    expect(within(tags).getByText("K101.TT01")).toBeInTheDocument();
  });
});

describe("operational alerts (ARC §10.3)", () => {
  it("shows administrators what needs attention, linked where it can be seen", async () => {
    const routes = asUser(ADMIN);
    routes["GET /ops/alerts"] = () => ({
      status: 200,
      body: [
        {
          kind: "source_stale",
          severity: "critical",
          text: "Source gw-1 has sent nothing for 12 min.",
          since: "2026-11-02T10:00:00Z",
          link: "/system/ingestion",
        },
        {
          kind: "job_queue",
          severity: "warning",
          text: "2 jobs waiting, the oldest for 14 min: is the worker running?",
          since: "2026-11-02T10:00:00Z",
          link: null,
        },
      ],
    });
    fakeApi(routes);
    renderApp("/system/ingestion");

    const panel = await screen.findByRole("region", { name: "Operational alerts" });
    expect(within(panel).getByText(/Source gw-1 has sent nothing/)).toBeInTheDocument();
    expect(within(panel).getByText(/2 jobs waiting/)).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/system/ingestion",
    );
  });
});
