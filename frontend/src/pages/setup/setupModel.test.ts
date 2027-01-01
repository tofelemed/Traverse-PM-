import { describe, expect, it } from "vitest";

import { type EquipmentSetup, rolesInUse } from "./setupModel";

const pump = (...mapped: string[]) =>
  ({
    type: { roles: ["bearing_temp", "flow", "seal_pot_level"].map((code) => ({ code })) },
    template: { required_roles: ["bearing_temp"] },
    tags: mapped.map((role) => ({ role })),
  }) as unknown as EquipmentSetup;
const shown = (row: EquipmentSetup) => rolesInUse(row).map((r) => r.code);

describe("the roles of a machine", () => {
  it("leaves out optional sensors it does not have, never a required one", () => {
    expect(shown(pump("flow"))).toEqual(["bearing_temp", "flow"]);
  });

  it("shows every role while nothing is mapped yet", () => {
    expect(shown(pump())).toHaveLength(3);
  });
});
