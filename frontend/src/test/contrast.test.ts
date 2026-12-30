import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * PDS §3.1, §8 (WCAG 1.4.3, 1.4.11): text colours reach 4.5:1 and graphical colours 3:1
 * against the panel surface, in the day and the night theme. Checked from the Traverse
 * token file the app loads.
 */
const css = readFileSync(resolve(__dirname, "../styles/tpm.css"), "utf8");

function tokens(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  const block = css.slice(start, css.indexOf("}", start));
  const found: Record<string, string> = {};
  for (const m of block.matchAll(/--traverse-([\w-]+):\s*(#[0-9a-fA-F]{6})/g)) {
    found[m[1]!] = m[2]!.toLowerCase();
  }
  return found;
}

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const [r, g, b] = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}

function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

const STATUS = ["danger", "warning", "success", "info", "unknown"].map((s) => `status-${s}-fg`);
const TEXT = ["text-primary", "text-secondary", ...STATUS];
const GRAPHICS = STATUS;

describe.each([
  ["day", '[data-theme="day"]'],
  ["night", '[data-theme="night"]'],
])("%s theme contrast", (_name, selector) => {
  const t = tokens(selector);
  it("reads the tokens", () => expect(Object.keys(t).length).toBeGreaterThan(10));
  it.each(TEXT)("text --traverse-%s reaches 4.5:1 on the panel", (name) => {
    expect(ratio(t[name]!, t["surface-panel"]!)).toBeGreaterThanOrEqual(4.5);
  });
  it.each(GRAPHICS)("graphic --traverse-%s reaches 3:1 on the panel", (name) => {
    expect(ratio(t[name]!, t["surface-panel"]!)).toBeGreaterThanOrEqual(3);
  });
});
