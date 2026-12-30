import { describe, expect, it } from "vitest";

import type { User } from "../../api/auth";
import { isAdministrator, isModelEngineer } from "../admin/adminModel";
import { canEditRegistry } from "../registry/registryModel";
import { canEditLibrary } from "./diagnosticsModel";

const as = (role: string): User =>
  ({ id: 1, username: role, display_name: role, roles: [{ role, scope_asset_id: null }] }) as User;

describe("screen permissions follow the ARC §9.2 matrix", () => {
  it("an Administrator may do everything an engineer may", () => {
    const admin = as("administrator");
    expect(canEditLibrary(admin)).toBe(true);
    expect(canEditRegistry(admin)).toBe(true);
    expect(isModelEngineer(admin)).toBe(true);
    expect(isAdministrator(admin)).toBe(true);
  });

  it("a Model Engineer edits the library but does not administer", () => {
    const engineer = as("model_engineer");
    expect(canEditLibrary(engineer)).toBe(true);
    expect(isAdministrator(engineer)).toBe(false);
  });

  it("an Analyst and a Viewer do not edit the library", () => {
    expect(canEditLibrary(as("analyst"))).toBe(false);
    expect(canEditLibrary(as("viewer"))).toBe(false);
  });
});
