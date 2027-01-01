/**
 * The filter bar above a list. Every page uses these parts and sets no size of its own: the
 * label stands inside the control, all controls have one height, and all lists one width, so
 * the bar takes a single line.
 */
import { type ReactNode, useId } from "react";

import { Icon, ICONS } from "./ui";

export function FilterBar({
  label = "Filters",
  children,
  end,
  onClear,
}: {
  label?: string;
  children: ReactNode;
  /** Count and actions of the list, at the right-hand end. */
  end?: ReactNode;
  /** Given only while a filter is set. */
  onClear?: (() => void) | false | null | "";
}) {
  return (
    <div className="fbar" role="group" aria-label={label}>
      {children}
      {onClear && (
        <button className="btn btn-g" type="button" onClick={onClear}>
          Clear
        </button>
      )}
      {end && <div className="fbar-end">{end}</div>}
    </div>
  );
}

export interface FilterOption {
  value: string;
  label: string;
}

export function FilterSelect({
  label,
  value,
  options,
  onChange,
  all = "All",
  wide = false,
}: {
  label: string;
  value: string;
  options: readonly (string | FilterOption)[];
  onChange: (value: string) => void;
  /** Text of the choice that filters nothing; null when the list has no such choice. */
  all?: string | null;
  /** For lists of long names, such as equipment; "mid" for a few words. */
  wide?: boolean | "mid";
}) {
  const id = useId();
  return (
    <div
      className={`fctl${wide ? (wide === "mid" ? " fmid" : " fwide") : ""}${value && all !== null ? " set" : ""}`}
    >
      <span>
        <label htmlFor={id}>{label}</label>
      </span>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {all !== null && <option value="">{all}</option>}
        {options.map((o) =>
          typeof o === "string" ? (
            <option key={o}>{o}</option>
          ) : (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ),
        )}
      </select>
    </div>
  );
}

export function FilterSearch({
  label = "Find",
  placeholder,
  value,
  onChange,
}: {
  label?: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className={`fctl${value ? " set" : ""}`}>
      <Icon d={ICONS.search} size={16} />
      <input
        type="search"
        aria-label={label}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

export function FilterDate({
  label,
  type = "date",
  value,
  onChange,
}: {
  label: string;
  type?: "date" | "datetime-local";
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className={`fctl fdate${value ? " set" : ""}`}>
      <span>
        <label htmlFor={id}>{label}</label>
      </span>
      <input id={id} type={type} value={value} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

export function FilterCheck({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="chk">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

/** "12 of 40": how many rows the filters leave; "…" or "—" while that is not known. */
export function Count({ shown, of, what }: { shown: number | string; of?: number; what: string }) {
  return (
    <span className="count num" role="status">
      {of === undefined || of === shown || typeof shown === "string" ? shown : `${shown} of ${of}`}{" "}
      {shown === 1 && (of ?? 1) === 1 ? what.replace(/s$/, "") : what}
    </span>
  );
}
