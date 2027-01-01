import { describe, expect, it } from "vitest";

import { ASSETS } from "../test/fakeApi";
import type { CaseSummary } from "../api/cases";
import type { Alert, Tag } from "../api/types";
import { alertNumber, assetPath, matchAssets, matchTags, searchHits } from "./assetSearch";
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
    expect(safeNext("https://evil.example")).toBe("/");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("/\\evil.example")).toBe("/");
    expect(safeNext(null)).toBe("/");
  });
});

describe("asset search", () => {
  it("ranks code prefix, then code, then name matches", () => {
    expect(matchAssets(ASSETS, "k-1").map((a) => a.code)).toEqual(["K-101"]);
    expect(matchAssets(ASSETS, "pump").map((a) => a.code)).toEqual(["P-104A"]);
    expect(matchAssets(ASSETS, "a").map((a) => a.code)).toEqual(["P-104A", "SA-AMM", "K-101"]);
    expect(matchAssets(ASSETS, "  ")).toEqual([]);
  });

  it("finds a tag as it is written or typed, and by what it measures", () => {
    const tag = (id: number, source_name: string, description: string) =>
      ({ id, source_name, description, asset_id: 6, asset_code: "K-101" }) as Tag;
    const tags = [
      tag(1, "K101.TI1012.PV", "K-101 discharge temperature"),
      tag(2, "K101.AI1013.PV", "CO₂ content"),
    ];
    const found = (text: string) => matchTags(tags, text).map((t) => t.id);
    expect(found("TI-1012")).toEqual([1]);
    expect(found("ti 1012")).toEqual([1]);
    expect(found("co2")).toEqual([2]);
    expect(found("t")).toEqual([]); // one letter matches nearly every tag
    expect(matchAssets(ASSETS, "K101").map((a) => a.code)).toEqual(["K-101"]);
  });

  it("finds alerts and cases by their number, and opens each where it belongs", () => {
    expect([alertNumber("A-49"), alertNumber("a49"), alertNumber("P-49")]).toEqual([49, 49, null]);
    const hits = searchHits({
      assets: [ASSETS[2]!],
      tags: [
        { id: 3, source_name: "K101.TI1012.PV", description: "", asset_id: 6 } as unknown as Tag,
      ],
      cases: [{ id: 8, number: "C-0008", title: "Worn bearing" } as CaseSummary],
      alert: { id: 49, severity: "Alert", asset_code: "K-101" } as Alert,
    });
    expect(hits.map((h) => h.to)).toEqual([
      "/assets/6",
      "/alerts?alert=49",
      "/cases/8",
      "/assets/6?tab=sensors",
    ]);
  });

  it("opens equipment on asset analysis and anything above on the unit view", () => {
    expect(assetPath(ASSETS[2]!)).toBe("/assets/6");
    expect(assetPath(ASSETS[1]!)).toBe("/units/5");
  });
});
