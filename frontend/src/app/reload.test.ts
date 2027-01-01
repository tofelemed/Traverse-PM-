import { beforeEach, describe, expect, it } from "vitest";

import { isMissingFile, mayReload } from "./reload";

describe("reloading after an upgrade", () => {
  beforeEach(() => sessionStorage.clear());

  it("recognises a page file that is no longer on the server, in each browser", () => {
    for (const text of [
      "Failed to fetch dynamically imported module: https://x/assets/Cases-1a2b.js",
      "error loading dynamically imported module",
      "Importing a module script failed.",
      "Unable to preload CSS for /assets/Cases-1a2b.css",
    ])
      expect(isMissingFile(new TypeError(text))).toBe(true);
    expect(isMissingFile(new TypeError("x is not a function"))).toBe(false);
  });

  it("reloads once, not for ever", () => {
    expect(mayReload(1_000_000)).toBe(true);
    expect(mayReload(1_005_000)).toBe(false);
    expect(mayReload(1_005_000 + 60_000)).toBe(true);
  });
});
