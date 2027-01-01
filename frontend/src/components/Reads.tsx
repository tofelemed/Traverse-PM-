import type { ReactNode } from "react";

import { errorMessages } from "../api/client";
import { Skeleton } from "./Skeleton";
import { type Read, failedReads } from "./readState";

/** The reads that failed, with the reason and a way to repeat them; nothing when none did. */
export function ReadError({ reads: all }: { reads: readonly Read[] }) {
  const reads = failedReads(all);
  if (!reads.length) return null;
  const why = [...new Set(reads.flatMap((r) => errorMessages(r.error)))];
  return (
    <div className="notice bad read-error" role="alert">
      <div>
        <b>The data could not be read.</b> {why.join(" ")}
      </div>
      <button
        className="btn btn-s btn-sm"
        type="button"
        onClick={() => reads.forEach((r) => void r.refetch())}
      >
        Try again
      </button>
    </div>
  );
}

/**
 * Shows its content only when everything it is made of has been read. Without this a list
 * that is still loading, or cannot be read, looks like an empty one: "0 alerts" when the
 * truth is "not known". A later refresh that fails keeps the content; the page frame then
 * says from when the figures are (ConnectionNotice).
 */
export function Reads({
  of,
  rows = 6,
  children,
}: {
  of: readonly Read[];
  rows?: number;
  children: ReactNode;
}) {
  if (failedReads(of).length) return <ReadError reads={of} />;
  if (of.some((r) => r.isLoading)) return <Skeleton rows={rows} />;
  return <>{children}</>;
}
