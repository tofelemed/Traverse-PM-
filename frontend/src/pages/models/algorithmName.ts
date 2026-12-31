const NAMES: Record<string, string> = { boosted: "Virtual sensors", median: "Median" };

/** The name people know an algorithm by: "AAKR", "PCA", "Virtual sensors". */
export function algorithmName(code: string): string {
  return NAMES[code] ?? code.toUpperCase();
}
