import { useQuery } from "@tanstack/react-query";

import { ANY_QUANTITY, fetchUnits } from "../../api/registry";

/** A unit from the catalogue: those of one quantity, or all of them, grouped by quantity. */
export function UnitSelect({
  id,
  label,
  value,
  quantity,
  disabled,
  describedBy,
  onChange,
}: {
  id?: string;
  label?: string;
  value: string;
  quantity?: string;
  disabled?: boolean;
  describedBy?: string;
  onChange: (unit: string) => void;
}) {
  const units = useQuery({
    queryKey: ["units"],
    queryFn: ({ signal }) => fetchUnits(signal),
    staleTime: Infinity,
  });
  const choices = (units.data ?? []).filter(
    (q) => !quantity || quantity === ANY_QUANTITY || q.code === quantity,
  );
  const listed = choices.some((q) => q.units.some((u) => u.symbol === value));
  return (
    <select
      id={id}
      className="sl"
      aria-label={label}
      aria-describedby={describedBy}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
    >
      {!listed && (
        <option value={value}>
          {value || "Choose unit"}
          {value && units.isSuccess && " (not in the units list)"}
        </option>
      )}
      {choices.map((q) => (
        <optgroup key={q.code} label={q.name}>
          {q.units.map((u) => (
            <option key={u.symbol} value={u.symbol}>
              {u.symbol} ({u.name})
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}
