import { describe, expect, it } from "vitest";

import type { AssetNode, ModelSummary } from "../../api/types";
import { MODELS } from "../../test/fakeApi";
import { type EquipmentSetup, describe as setupOf, rolesInUse } from "./setupModel";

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

describe("the readiness of a machine", () => {
  it("is not that it is scoring once scoring has stopped", () => {
    const node = { id: 6, code: "K-101", asset_type: null } as unknown as AssetNode;
    const models = MODELS as unknown as ModelSummary[];
    const readiness = (stopped?: (m: ModelSummary) => boolean) =>
      setupOf(node, [], [], [], models, new Map(), stopped).readiness;
    expect(readiness()).toBe("ready");
    expect(readiness(() => true)).toBe("cannot");
  });
});
