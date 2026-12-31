import { describe, expect, it } from "vitest";

import { ASSETS } from "../test/fakeApi";
import { assetPath, matchAssets } from "./assetSearch";
import { safeNext } from "./navigation";
import { movedTo } from "./legacy";
import { findScreen } from "./useScreen";
import { resolveTimeRange, timeRangeParams } from "./timeRange";

const NOW = new Date("2026-10-21T12:00:00Z");

describe("time range in the URL", () => {
  it("defaults to the last 7 days", () => {
    const range = resolveTimeRange(new URLSearchParams(), NOW);
    expect(range.preset).toBe("7d");
    expect(range.from.toISOString()).toBe("2026-10-14T12:00:00.000Z");
  });

  it("reads a preset, a custom range, and ignores nonsense", () => {
    expect(resolveTimeRange(new URLSearchParams("range=24h"), NOW).from.toISOString()).toBe(
      "2026-10-20T12:00:00.000Z",
    );
    const custom = resolveTimeRange(
      new URLSearchParams("from=2026-10-01T00:00:00Z&to=2026-10-02T00:00:00Z"),
      NOW,
    );
    expect(custom.preset).toBeNull();
    expect(custom.to.toISOString()).toBe("2026-10-02T00:00:00.000Z");
    expect(resolveTimeRange(new URLSearchParams("range=5y&from=x&to=y"), NOW).preset).toBe("7d");
    expect(
      resolveTimeRange(
        new URLSearchParams("from=2026-10-02T00:00:00Z&to=2026-10-01T00:00:00Z"),
        NOW,
      ).preset,
    ).toBe("7d");
  });

  it("carries only the time range onto other screens' links", () => {
    expect(timeRangeParams(new URLSearchParams("range=30d&alert=4&sort=x")).toString()).toBe(
      "range=30d",
    );
  });
});

describe("routes", () => {
  it("maps URLs to screen IDs, most specific first", () => {
    expect(findScreen("/fleet")?.id).toBe("overview");
    expect(findScreen("/assets/6")?.id).toBe("analysis");
    expect(findScreen("/models/3/build/2")?.id).toBe("builder");
    expect(findScreen("/setup/equipment/new")?.id).toBe("add-equipment");
    expect(findScreen("/nowhere")).toBeNull();
  });

  it("sends every earlier address to its new place, keeping its other parameters", () => {
    const moved: [string, string, string][] = [
      ["/assets", "", "/equipment"],
      ["/assets/6/diagnostics", "", "/assets/6?tab=diagnosis"],
      ["/reports", "", "/performance"],
      ["/setup/hierarchy", "?import=1", "/setup/plant?import=1"],
      ["/setup/equipment", "", "/setup/plant?view=list"],
      ["/setup/roles", "", "/setup/types?tab=roles"],
      ["/setup/data-quality", "", "/sensors?tab=rules"],
      ["/setup/history/upload", "?asset=6", "/setup/history?asset=6&upload=1"],
      ["/system/users", "?tab=keys", "/admin?tab=keys"],
      ["/system/audit", "", "/admin?tab=audit"],
      ["/system/notifications", "?tab=log", "/admin?tab=notification-log"],
      ["/admin", "?tab=rules", "/sensors?tab=rules"],
      ["/admin/registry", "?tab=tags", "/setup/tags"],
      ["/admin/registry", "", "/setup"],
    ];
    for (const [path, search, target] of moved) {
      expect(movedTo(path, search)).toBe(target);
      const [to = "", query = ""] = target.split("?");
      expect(findScreen(to), to).not.toBeNull();
      expect(movedTo(to, `?${query}`), "no second move").toBeNull();
    }
    expect(movedTo("/admin", "?tab=audit")).toBeNull();
    expect(movedTo("/nowhere", "")).toBeNull();
  });

  it("only follows sign-in to a path inside the app", () => {
    expect(safeNext("/assets/6?range=24h")).toBe("/assets/6?range=24h");
    expect(safeNext("https://evil.example")).toBe("/fleet");
    expect(safeNext("//evil.example")).toBe("/fleet");
    expect(safeNext("/\\evil.example")).toBe("/fleet");
    expect(safeNext(null)).toBe("/fleet");
  });
});

describe("asset search", () => {
  it("ranks code prefix, then code, then name matches", () => {
    expect(matchAssets(ASSETS, "k-1").map((a) => a.code)).toEqual(["K-101"]);
    expect(matchAssets(ASSETS, "pump").map((a) => a.code)).toEqual(["P-104A"]);
    expect(matchAssets(ASSETS, "a").map((a) => a.code)).toEqual(["P-104A", "SA-AMM", "K-101"]);
    expect(matchAssets(ASSETS, "  ")).toEqual([]);
  });

  it("opens equipment on asset analysis and anything above on the unit view", () => {
    expect(assetPath(ASSETS[2]!)).toBe("/assets/6");
    expect(assetPath(ASSETS[1]!)).toBe("/units/5");
  });
});
