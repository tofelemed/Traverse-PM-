import type { InputHTMLAttributes } from "react";

/** A number field that can be emptied: an empty field is NaN, never a silent 0. */
export function NumberInput({
  value,
  onChange,
  ...rest
}: Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "type"> & {
  value: number;
  onChange: (value: number) => void;
}) {
  return (
    <input
      className="in"
      {...rest}
      type="number"
      value={Number.isFinite(value) ? value : ""}
      onChange={(e) => onChange(e.target.value === "" ? NaN : Number(e.target.value))}
    />
  );
}
