/** Outline icon, 24 x 24 path data. */
export function Icon({ d, size }: { d: string; size?: 16 | 20 }) {
  return (
    <svg
      className={`ico${size ? ` ico${size}` : ""}`}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
    >
      <path d={d} />
    </svg>
  );
}
