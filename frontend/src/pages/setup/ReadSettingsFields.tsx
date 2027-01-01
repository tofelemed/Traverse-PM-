import { useId, useState } from "react";

import type { ReadSettings } from "../../api/profiles";
import { DELIMITERS, TIME_FORMATS, ZONES } from "./profileForm";

const OTHER = "__other";

/**
 * How a history file is read: the layout, its columns, separator, decimal mark, time
 * format and the time zone of times written without an offset. With the file's columns,
 * the column fields are lists of them; otherwise they are typed.
 */
export function ReadSettingsFields({
  value,
  onChange,
  columns,
}: {
  value: ReadSettings;
  onChange: (next: ReadSettings) => void;
  columns?: readonly string[] | null;
}) {
  const id = useId();
  const preset = TIME_FORMATS.some((t) => t.value === value.ts_format);
  const [custom, setCustom] = useState(!preset);
  const set = <K extends keyof ReadSettings>(key: K, v: ReadSettings[K]) =>
    onChange({ ...value, [key]: v });
  const fields: [keyof ReadSettings, string][] = [
    ["ts_column", "Time"],
    ...(value.layout === "wide"
      ? []
      : ([
          ["tag_column", "Tag"],
          ["value_column", "Value"],
          ["quality_column", "Quality"],
        ] as [keyof ReadSettings, string][])),
  ];
  return (
    <>
      <div className="fg">
        <div className="fld">
          <label htmlFor={`${id}-layout`}>Format</label>
          <select
            id={`${id}-layout`}
            className="sl"
            value={value.layout ?? ""}
            onChange={(e) => set("layout", (e.target.value || null) as ReadSettings["layout"])}
          >
            <option value="">Detect from the columns</option>
            <option value="long">Long: one row per tag and time</option>
            <option value="wide">Wide: one column per tag</option>
          </select>
        </div>
        <div className="fld">
          <label htmlFor={`${id}-sep`}>Separator</label>
          <select
            id={`${id}-sep`}
            className="sl"
            value={value.delimiter}
            onChange={(e) => set("delimiter", e.target.value)}
          >
            {DELIMITERS.map((d) => (
              <option key={d.label} value={d.value}>
                {d.label}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="fg f4">
        {fields.map(([k, label]) => (
          <div className="fld" key={k}>
            <label htmlFor={`${id}-${k}`}>{label} column</label>
            {columns?.length ? (
              <select
                id={`${id}-${k}`}
                className="sl mono"
                value={String(value[k])}
                onChange={(e) => set(k, e.target.value)}
              >
                {k === "quality_column" ? (
                  <option value="">None: all samples are good</option>
                ) : (
                  !value[k] && <option value="">Choose a column</option>
                )}
                {value[k] && !columns.includes(String(value[k])) && (
                  <option>{String(value[k])}</option>
                )}
                {columns.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            ) : (
              <input
                id={`${id}-${k}`}
                className="in mono"
                value={String(value[k])}
                placeholder={k === "quality_column" ? "None: all samples are good" : undefined}
                onChange={(e) => set(k, e.target.value)}
              />
            )}
          </div>
        ))}
      </div>
      <div className="fg">
        <div className="fld">
          <label htmlFor={`${id}-tf`}>Time format</label>
          <select
            id={`${id}-tf`}
            className="sl"
            value={custom ? OTHER : (value.ts_format ?? "")}
            onChange={(e) => {
              const v = e.target.value;
              setCustom(v === OTHER);
              if (v !== OTHER) set("ts_format", v || null);
            }}
          >
            {TIME_FORMATS.map((t) => (
              <option key={t.label} value={t.value ?? ""}>
                {t.label}
              </option>
            ))}
            <option value={OTHER}>Other (strftime codes)</option>
          </select>
          {custom && (
            <input
              className="in mono"
              aria-label="Time format codes"
              placeholder="For example %d/%m/%Y %H:%M:%S"
              value={value.ts_format ?? ""}
              onChange={(e) => set("ts_format", e.target.value || null)}
            />
          )}
        </div>
        <div className="fld">
          <label htmlFor={`${id}-tz`}>Time zone of times without an offset</label>
          <input
            id={`${id}-tz`}
            className="in"
            list={`${id}-zones`}
            placeholder="None: each time must carry its offset"
            value={value.timezone ?? ""}
            onChange={(e) => set("timezone", e.target.value.trim() || null)}
          />
          <datalist id={`${id}-zones`}>
            {ZONES.map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
        </div>
        <div className="fld">
          <label htmlFor={`${id}-dec`}>Decimal mark</label>
          <select
            id={`${id}-dec`}
            className="sl"
            value={value.decimal}
            onChange={(e) => set("decimal", e.target.value)}
          >
            <option value=".">Point: 1234.5</option>
            <option value=",">Comma: 1.234,5</option>
          </select>
        </div>
      </div>
    </>
  );
}
