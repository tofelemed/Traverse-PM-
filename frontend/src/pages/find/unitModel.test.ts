import { expect, it } from "vitest";

import type { AssetNode } from "../../api/types";
import { worstUnit } from "./unitModel";

const unit = (code: string, band: string | null, health: number | null) =>
  ({ code, band, health }) as AssetNode;

it("opens the unit that needs attention first", () => {
  const units = [
    unit("U1", null, null),
    unit("U2", "Healthy", 95),
    unit("U3", "Watch", 55),
    unit("U4", "Alert", 40),
    unit("U5", "Alert", 12),
  ];
  expect(worstUnit(units).code).toBe("U5");
  expect(worstUnit(units.slice(0, 3)).code).toBe("U3");
  expect(worstUnit(units.slice(0, 1)).code).toBe("U1");
});
