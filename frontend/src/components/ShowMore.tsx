/** Under a long list: loads or draws the next rows. */
export function ShowMore({
  shown,
  of,
  pending = false,
  onClick,
}: {
  shown: number;
  /** How many there are, where that is known. */
  of?: number;
  pending?: boolean;
  onClick: () => void;
}) {
  return (
    <div className="more">
      <button className="btn btn-s" type="button" disabled={pending} onClick={onClick}>
        {pending ? "Loading…" : "Show more"}
      </button>
      <span className="meta num">
        {shown.toLocaleString()} {of === undefined ? "shown" : `of ${of.toLocaleString()}`}
      </span>
    </div>
  );
}
