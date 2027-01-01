/** A low and a high value on one line: an instrument range, the alarm limits, the trip limits. */
export function PairField({
  id,
  label,
  name,
  value,
  onChange,
  placeholder,
}: {
  id: string;
  label: string;
  /** What each value is called: "Alarm" gives "Alarm low" and "Alarm high". */
  name: string;
  value: readonly [string, string];
  onChange: (value: [string, string]) => void;
  placeholder?: string;
}) {
  const [lo, hi] = value;
  return (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      <span className="pair">
        <input
          id={id}
          className="in num"
          inputMode="decimal"
          aria-label={`${name} low`}
          placeholder={placeholder}
          value={lo}
          onChange={(e) => onChange([e.target.value, hi])}
        />
        <span className="sec">to</span>
        <input
          className="in num"
          inputMode="decimal"
          aria-label={`${name} high`}
          placeholder={placeholder}
          value={hi}
          onChange={(e) => onChange([lo, e.target.value])}
        />
      </span>
    </div>
  );
}
