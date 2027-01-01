/** What a page needs to know of a read; every useQuery result fits. */
export interface Read {
  data: unknown;
  error: unknown;
  /** Reading for the first time. False for a read the page does not make (not enabled). */
  isLoading: boolean;
  refetch: () => unknown;
}

export const failedReads = (reads: readonly Read[]) =>
  reads.filter((r) => r.error !== null && r.data === undefined);

/** A figure from one read: dots while it is being read, a dash when it could not be. */
export function known<T>(read: Read, value: T): T | "…" | "—" {
  if (read.data !== undefined) return value;
  if (read.error !== null) return "—";
  return read.isLoading ? "…" : value;
}
