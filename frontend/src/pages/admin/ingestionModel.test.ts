import { describe, expect, it } from "vitest";

import type { SourceHealth } from "../../api/ingestion";
import { sourceState } from "./ingestionModel";

const SOURCE: SourceHealth = {
  source: "gw-1",
  last_received_at: "2026-12-31T10:00:00Z",
  last_sample_ts: "2026-12-31T10:00:00Z",
  accepted_total: 10,
  rejected_total: 0,
  per_minute: 1,
  interval_s: 60,
  tags: 1,
  stale: false,
  stale_after_s: 120,
  skew_s: 0,
  skewed: false,
};

describe("the state of a source", () => {
  it("names the worst first", () => {
    expect(sourceState(SOURCE)).toEqual({ text: "Receiving", warn: false });
    const skewed = { ...SOURCE, skewed: true };
    expect(sourceState(skewed).text).toBe("Receiving, clock skew");
    const refused = { ...skewed, refused_since: "2026-12-31T09:50:00Z" };
    expect(sourceState(refused)).toEqual({ text: "All samples refused", warn: true });
    expect(sourceState({ ...refused, stale: true }).text).toBe("Stale");
    expect(sourceState({ ...SOURCE, last_received_at: null }).warn).toBe(true);
  });
});
