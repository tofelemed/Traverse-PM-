/** Import profiles in the browser: the read settings, the editor's form, and reading the
 * first lines of a CSV with a profile's separator. */
import type { ImportProfile, ProfileIn, ReadSettings, UnitRule } from "../../api/profiles";
import { readNumber } from "../../app/numbers";

export const DEFAULT_SETTINGS: ReadSettings = {
  layout: null,
  ts_column: "ts",
  tag_column: "tag",
  value_column: "value",
  quality_column: "quality",
  delimiter: ",",
  decimal: ".",
  ts_format: null,
  timezone: null,
};

export const DELIMITERS = [
  { value: ",", label: "Comma ( , )" },
  { value: ";", label: "Semicolon ( ; )" },
  { value: "\t", label: "Tab" },
  { value: "|", label: "Bar ( | )" },
];

/** Common time formats, written as an example of 31 January 2026, 13:45:30. */
export const TIME_FORMATS: { value: string | null; label: string }[] = [
  { value: null, label: "ISO 8601: 2026-01-31T13:45:30" },
  { value: "%Y-%m-%d %H:%M:%S", label: "2026-01-31 13:45:30" },
  { value: "%d/%m/%Y %H:%M:%S", label: "31/01/2026 13:45:30" },
  { value: "%d/%m/%Y %H:%M", label: "31/01/2026 13:45" },
  { value: "%m/%d/%Y %H:%M:%S", label: "01/31/2026 13:45:30 (US)" },
  { value: "%m/%d/%Y %I:%M:%S %p", label: "01/31/2026 01:45:30 PM (US)" },
  { value: "%d.%m.%Y %H:%M:%S", label: "31.01.2026 13:45:30" },
  { value: "%d-%b-%Y %H:%M:%S", label: "31-Jan-2026 13:45:30" },
];

export const ZONES = [
  "UTC",
  "Asia/Dubai",
  "Asia/Riyadh",
  "Asia/Qatar",
  "Asia/Muscat",
  "Asia/Kolkata",
  "Europe/London",
  "Europe/Amsterdam",
  "America/Chicago",
  "America/Houston",
];

/** The separator a CSV header line most likely uses. */
export function detectDelimiter(header: string): string {
  let best = ",";
  let most = 0;
  for (const { value } of DELIMITERS) {
    const n = header.split(value).length - 1;
    if (n > most) {
      best = value;
      most = n;
    }
  }
  return best;
}

export function splitLine(line: string, delimiter: string): string[] {
  return line.split(delimiter).map((c) => c.trim().replace(/^"|"$/g, ""));
}

/** Which column holds what, as far as the names say; "" where they do not. */
export function matchColumns(columns: readonly string[]): Partial<ReadSettings> {
  const left = new Set(columns);
  const take = (...patterns: RegExp[]) => {
    for (const p of patterns)
      for (const c of left)
        if (p.test(c)) {
          left.delete(c);
          return c;
        }
    return "";
  };
  const long = columns.length <= 5 && columns.some((c) => /tag|name|point/i.test(c));
  const ts_column = take(/^ts$/i, /time/i, /date/i);
  if (!long) return { layout: "wide", ts_column };
  const tag_column = take(/^tag$/i, /tag/i, /name|point/i);
  let value_column = take(/^value$/i, /val/i);
  const quality_column = take(/^quality$/i, /qual/i, /status/i);
  // One column left over is the value, whatever it is called.
  if (!value_column && left.size === 1) value_column = [...left][0]!;
  return { layout: "long", ts_column, tag_column, value_column, quality_column };
}

/** What is missing before a file can be read with these columns. */
export function columnProblems(s: ReadSettings): string[] {
  const needed: [string, string][] =
    s.layout === "wide"
      ? [["time", s.ts_column]]
      : [
          ["time", s.ts_column],
          ["tag", s.tag_column],
          ["value", s.value_column],
        ];
  const missing = needed.filter(([, c]) => !c.trim()).map(([what]) => `Choose the ${what} column.`);
  if (missing.length) return missing;
  const used = needed.map(([, c]) => c).concat(s.layout !== "wide" ? s.quality_column || [] : []);
  return new Set(used).size < used.length ? ["Each column can be used once."] : [];
}

export interface AliasRow {
  file: string; // the name in the file
  tag: string; // the registry tag name
}

export interface UnitRow {
  tag: string;
  mode: "unit" | "custom";
  from_unit: string;
  scale: string;
  offset: string;
}

export interface ProfileForm {
  name: string;
  description: string;
  source: string;
  settings: ReadSettings;
  aliases: AliasRow[];
  units: UnitRow[];
}

/** The editor's form for a profile, or a new one; `names` adds alias rows to fill in
 * (the names a check found unregistered). */
export function profileForm(
  profile: ImportProfile | null,
  defaults: { source: string; settings?: ReadSettings; names?: readonly string[] },
): ProfileForm {
  const aliases: AliasRow[] = Object.entries(profile?.aliases ?? {}).map(([file, tag]) => ({
    file,
    tag,
  }));
  for (const name of defaults.names ?? [])
    if (!aliases.some((a) => a.file === name)) aliases.push({ file: name, tag: "" });
  const units: UnitRow[] = Object.entries(profile?.units ?? {}).map(([tag, rule]) =>
    "from_unit" in rule
      ? { tag, mode: "unit", from_unit: rule.from_unit, scale: "1", offset: "0" }
      : {
          tag,
          mode: "custom",
          from_unit: "",
          scale: String(rule.scale),
          offset: String(rule.offset),
        },
  );
  return {
    name: profile?.name ?? "",
    description: profile?.description ?? "",
    source: profile?.source ?? defaults.source,
    settings: { ...DEFAULT_SETTINGS, ...(profile?.settings ?? defaults.settings ?? {}) },
    aliases,
    units,
  };
}

/** What must be fixed before the profile can be saved (the server checks the registry). */
export function profileProblems(f: ProfileForm): string[] {
  const out: string[] = [];
  if (!/^[A-Za-z0-9 _.()-]{1,64}$/.test(f.name.trim()))
    out.push("Name: 1 to 64 letters, digits, spaces or . _ - ( )");
  if (!f.source) out.push("Choose the data source the files come from.");
  out.push(...columnProblems(f.settings));
  const seen = new Set<string>();
  for (const a of f.aliases) {
    const name = a.file.trim();
    if (!name || !a.tag) out.push("Each alias needs the name in the file and a registry tag.");
    else if (seen.has(name)) out.push(`Alias ${name} is listed twice.`);
    seen.add(name);
  }
  const tags = new Set<string>();
  for (const u of f.units) {
    if (!u.tag) out.push("Choose the tag of each unit rule.");
    else if (tags.has(u.tag)) out.push(`${u.tag} has two unit rules.`);
    tags.add(u.tag);
    if (u.mode === "unit" && !u.from_unit)
      out.push(`Choose the file's unit for ${u.tag || "a tag"}.`);
    if (u.mode === "custom" && (!readNumber(u.scale) || readNumber(u.offset) === null))
      out.push(`${u.tag || "A tag"}: the scale is a number other than 0 and the offset a number.`);
  }
  return [...new Set(out)];
}

export function profileBody(f: ProfileForm): ProfileIn {
  const units: Record<string, UnitRule> = {};
  for (const u of f.units)
    units[u.tag] =
      u.mode === "unit"
        ? { from_unit: u.from_unit }
        : { scale: readNumber(u.scale)!, offset: readNumber(u.offset)! };
  return {
    name: f.name.trim(),
    description: f.description.trim(),
    source: f.source,
    settings: {
      ...f.settings,
      ts_format: f.settings.ts_format || null,
      timezone: f.settings.timezone || null,
    },
    aliases: Object.fromEntries(f.aliases.map((a) => [a.file.trim(), a.tag])),
    units,
  };
}

/** A one-line summary of how a profile reads its files. */
export function settingsSummary(s: ReadSettings): string {
  const sep = DELIMITERS.find((d) => d.value === s.delimiter)?.label.split(" ")[0] ?? s.delimiter;
  const time = TIME_FORMATS.find((t) => t.value === s.ts_format)?.label ?? s.ts_format;
  return [
    s.layout === "wide"
      ? "One column per tag"
      : s.layout === "long"
        ? "One row per value"
        : "Layout detected",
    `${sep} separated`,
    s.decimal === "," ? "decimal comma" : "decimal point",
    s.ts_format ? `times as ${time}` : "ISO 8601 times",
    s.timezone ? `in ${s.timezone}` : "with their offset",
  ].join(", ");
}
