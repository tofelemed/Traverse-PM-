import { formatDuration } from "../../app/format";
import { sentence } from "../../app/sentence";

const NAMES: Record<string, string> = { cycle_s: "Scoring cycle", settle_s: "Settling time" };

/** The training parameters in words: name and value. What is not used, and the random seed, which
 * is in the audit record, are left out. `sensor` names a sensor, or the role of one. */
export function parameters(
  params: Record<string, unknown>,
  sensor: (code: string) => string = (code) => code,
): [string, string][] {
  return Object.entries(params)
    .filter(([k, v]) => k !== "seed" && v !== 0 && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => [
      NAMES[k] ?? sentence(k),
      Array.isArray(v)
        ? v.map(String).map(sensor).join(", ")
        : k.endsWith("_s") && typeof v === "number"
          ? formatDuration(v * 1000)
          : String(v),
    ]);
}
