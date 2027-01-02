import { type InputHTMLAttributes, useState } from "react";

import { NUMBER_HINT, readNumber } from "../app/numbers";

const read = (text: string) => (text.trim() ? (readNumber(text) ?? NaN) : null);
const shown = (value: number | null) =>
  value === null || Number.isNaN(value) ? "" : String(value);

/**
 * A number field that can be emptied: an empty field is null, never a silent 0, and a text that
 * is not clear as a number is NaN and says so. It is a text field because the browser's own
 * number field drops what it does not know: "2,5" would become 25.
 */
export function NumberInput({
  value,
  onChange,
  ...rest
}: Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "value" | "onChange" | "type" | "min" | "max" | "step"
> & {
  value: number | null;
  onChange: (value: number | null) => void;
}) {
  const [text, setText] = useState(shown(value));
  const [last, setLast] = useState(value);
  if (!Object.is(last, value)) {
    setLast(value);
    // Not what was typed: it was reset, or a proposal was taken over.
    if (!Object.is(read(text), value)) setText(shown(value));
  }
  const unclear = Number.isNaN(read(text));
  return (
    <>
      <input
        className="in"
        {...rest}
        inputMode="decimal"
        aria-invalid={unclear || undefined}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          onChange(read(e.target.value));
        }}
      />
      {unclear && <span className="err">{NUMBER_HINT}</span>}
    </>
  );
}
