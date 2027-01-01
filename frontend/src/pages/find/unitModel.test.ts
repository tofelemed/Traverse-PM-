import { expect, it } from "vitest";

import type { AssetNode } from "../../api/types";
import { worstFirst } from "./unitModel";

const unit = (code: string, band: string | null, health: number | null) =>
  ({ code, band, health }) as AssetNode;

it("lists first the unit that needs attention, and last the one without monitoring", () => {
  const units = [
    unit("U1", null, null),
    unit("U2", "Healthy", 95),
    unit("U3", "Watch", 55),
    unit("U4", "Alert", 40),
    unit("U5", "Alert", 12),
    unit("U6", "Unknown", null),
    unit("U7", "Not running", null),
  ];
  expect(worstFirst(units).map((u) => u.code)).toEqual(["U5", "U4", "U3", "U6", "U2", "U7", "U1"]);
});
