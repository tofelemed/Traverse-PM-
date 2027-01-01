import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { tagOf } from "../../test/answers";
import { fakeApi, unitRoutes } from "../../test/fakeApi";
import type { EquipmentSetup } from "./setupModel";
import { RegisterDialog } from "./TagMappingPage";

const ROWS = [
  {
    node: { id: 1, code: "P-101", name: "Feed pump" },
    type: {
      roles: [{ code: "de_bearing_temp", name: "Drive-end bearing temperature", unit: "°C" }],
    },
    tags: [],
  },
] as unknown as EquipmentSetup[];

function open() {
  const { calls } = fakeApi({
    ...unitRoutes,
    "GET /gateway-sources": () => ({
      status: 200,
      body: [{ code: "gw-1", name: "Plant OPC", description: "", tags: 4 }],
    }),
    "POST /tags": (c) => ({ status: 201, body: tagOf(9, c.body) }),
  });
  let closed = false;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RegisterDialog item={null} rows={ROWS} onClose={() => (closed = true)} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup(), closed: () => closed };
}

describe("register a tag", () => {
  it("says what is missing before sending anything", async () => {
    const { calls, user } = open();
    await user.click(screen.getByRole("button", { name: "Register tag" }));
    expect(screen.getByText("Choose the gateway source.")).toBeTruthy();
    expect(screen.getByText("Give the tag name as the gateway sends it.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("registers a new tag on a role before its data arrives", async () => {
    const { calls, user, closed } = open();
    await waitFor(() => expect(screen.getByRole("option", { name: /gw-1/ })).toBeTruthy());
    await user.selectOptions(screen.getByLabelText("Gateway source"), "gw-1");
    await user.type(screen.getByLabelText("Tag name, as the gateway sends it"), "P101.TI2.PV");
    await user.selectOptions(screen.getByLabelText("Equipment"), "P-101");
    await user.selectOptions(screen.getByLabelText("Role"), "de_bearing_temp");
    await user.type(screen.getByLabelText("Alarm high"), "95");
    await user.clear(screen.getByLabelText("Sample interval (s)"));
    await user.type(screen.getByLabelText("Sample interval (s)"), "10");
    await user.click(screen.getByRole("button", { name: "Register tag" }));
    await waitFor(() => expect(closed()).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({
      source: "gw-1",
      source_name: "P101.TI2.PV",
      asset: "P-101",
      unit: "°C",
      alarm_lo: null,
      alarm_hi: 95,
      trip_hi: null,
      interval_s: 10,
      role: "de_bearing_temp",
    });
  });
});
