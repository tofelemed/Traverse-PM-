import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { AssetNode } from "../../api/types";
import { comparisonOf } from "../../test/calculatedFake";
import { ASSETS, TREE, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { find } from "../../app/scope";
import { renderApp } from "../../test/renderApp";
import { MAX_OTHERS, chosenOthers, linePoints, sameType } from "./compareModel";

const NOW = Date.parse("2026-10-21T08:00:00Z");

const asset = (id: number, type: string | null): AssetNode =>
  ({
    id,
    code: `P-${id}`,
    name: `Pump ${id}`,
    level: "equipment",
    asset_type: type,
    children: [],
  }) as unknown as AssetNode;
const unit = (id: number, children: AssetNode[]): AssetNode =>
  ({ id, code: `U-${id}`, level: "unit", asset_type: null, children }) as unknown as AssetNode;
const PLANT = [
  unit(1, [asset(11, "pump"), asset(12, "fan")]),
  unit(
    2,
    [20, 21, 22, 23, 24].map((id) => asset(id, "pump")),
  ),
  unit(3, [asset(31, null), asset(32, null)]),
];

describe("which machines are compared", () => {
  it("offers equipment of the same type, that of the same unit first", () => {
    expect(sameType(PLANT, 20).map((a) => [a.node.id, a.sameUnit])).toEqual([
      [21, true],
      [22, true],
      [23, true],
      [24, true],
      [11, false],
    ]);
    expect(sameType(PLANT, 12)).toEqual([]); // the only fan
    expect(sameType(PLANT, 31)).toEqual([]); // two machines without a type are not alike
  });

  it("begins with the same unit, and keeps to the address after that", () => {
    const alike = sameType(PLANT, 20);
    expect(chosenOthers(null, alike)).toEqual([21, 22, 23]);
    expect(chosenOthers(null, sameType(PLANT, 11))).toEqual([]); // none in its unit
    expect(chosenOthers("11,22", alike)).toEqual([11, 22]);
    expect(chosenOthers("", alike)).toEqual([]); // all left out
    // Not the same type, twice, or too many.
    expect(chosenOthers("12,99,21,21,22,23,24", alike)).toEqual([21, 22, 23]);
    expect(MAX_OTHERS).toBe(3);
  });

  it("breaks a line while the machine does not run", () => {
    const data = comparisonOf([asset(20, "pump"), asset(21, "pump")], NOW);
    const points = linePoints(data, data.machines[1]!.values);
    expect(points).toHaveLength(24);
    expect(points[8]).toEqual([Date.parse(data.ts[8]!) + 1_800_000, null]);
    expect(points[7]![1]).not.toBeNull();
  });
});

/** The demo plant with its two pumps of one type. */
function routes(): ReturnType<typeof sessionRoutes> {
  const typed = (n: AssetNode): AssetNode => ({
    ...n,
    asset_type: n.level === "equipment" && n.code.startsWith("P-") ? "centrifugal_pump" : null,
    children: n.children.map(typed),
  });
  const tree = (TREE as unknown as AssetNode[]).map(typed);
  const one = (id: number) => () => ({
    status: 200,
    body: {
      ...ASSETS.find((a) => a.id === id)!,
      ancestors: [],
      health: { ...find(tree, id)!, models: [] },
    },
  });
  const noLoops = () => ({ status: 200, body: { loops: [], instruments: [] } });
  return {
    ...sessionRoutes(true),
    "GET /assets": (c) =>
      c.query.get("tree") === "true"
        ? { status: 200, body: tree }
        : { status: 200, body: { items: ASSETS, next_cursor: null } },
    "GET /assets/6": one(6),
    "GET /assets/7": one(7),
    "GET /assets/6/loops": noLoops,
    "GET /assets/7/loops": noLoops,
    "GET /assets/7/comparison": (c) => ({
      status: 200,
      body: comparisonOf(
        [7, ...c.query.getAll("with").map(Number)].map((id) => ({
          id,
          code: id === 7 ? "P-104A" : "P-202",
          name: "Pump",
        })),
        NOW,
        c.query.get("role"),
      ),
    }),
  };
}

describe("the Compare tab", () => {
  it("shows health and one measurement of both machines, and the address keeps the choice", async () => {
    const { calls } = fakeApi(routes());
    const user = userEvent.setup();
    const { router } = renderApp("/assets/7?tab=compare&with=8");
    await screen.findByRole("img", { name: /Health of each machine/ });
    expect(screen.getAllByText("Pump P-202")).toHaveLength(2); // under both charts

    await user.selectOptions(screen.getByLabelText("Measurement"), "flow");
    await screen.findByRole("img", { name: /Flow of each machine/ });
    await user.click(screen.getByRole("button", { name: "Leave out P-202" }));
    await waitFor(() => expect(screen.queryAllByText("Pump P-202")).toHaveLength(0));
    const search = new URLSearchParams(router.state.location.search);
    expect([search.get("tab"), search.get("role"), search.get("with")]).toEqual([
      "compare",
      "flow",
      "",
    ]);
    const asked = calls.filter((c) => c.path === "/assets/7/comparison").at(-1)!;
    expect(asked.query.getAll("with")).toEqual([]);
    expect(asked.query.get("role")).toBe("flow");
  });

  it("is not there without another machine of the type", async () => {
    fakeApi(routes());
    renderApp("/assets/6");
    await screen.findByRole("tab", { name: "Maintenance" });
    expect(screen.queryByRole("tab", { name: "Compare" })).toBeNull();
  });
});
