import { formatDateTime } from "../app/format";
import { useStaleReads } from "../app/staleReads";

/** Above every page: says from when the figures are once they can no longer be refreshed. */
export function ConnectionNotice() {
  const stale = useStaleReads();
  if (!stale) return null;
  return (
    <div className="notice warn read-error" role="alert">
      <div>
        <b>{stale.lost ? "Connection to the server lost." : "Some figures were not refreshed."}</b>{" "}
        What you see is from {formatDateTime(stale.from)}.
      </div>
      <button className="btn btn-s btn-sm" type="button" onClick={stale.retry}>
        Try again
      </button>
    </div>
  );
}
