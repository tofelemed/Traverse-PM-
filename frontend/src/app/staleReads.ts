import { type Query, type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";

import { ApiError } from "../api/client";
import { ME_KEY } from "./queryClient";

/** The server did not answer, or a proxy answered for it. */
const unreachable = (error: unknown) =>
  error instanceof ApiError && [0, 502, 503, 504].includes(error.status);

/** A figure on screen whose refresh failed: what is shown is older than it should be. */
function stale(query: Query): boolean {
  const { data, error, status } = query.state;
  return (
    query.getObserversCount() > 0 &&
    query.queryKey[0] !== ME_KEY[0] &&
    status === "error" &&
    data !== undefined &&
    error instanceof ApiError &&
    (error.status === 0 || error.status >= 500)
  );
}

function snapshot(client: QueryClient): string {
  const old = client.getQueryCache().getAll().filter(stale);
  if (!old.length) return "";
  const from = Math.min(...old.map((q) => q.state.dataUpdatedAt));
  return `${old.some((q) => unreachable(q.state.error)) ? "lost" : "failed"}:${from}`;
}

export interface StaleReads {
  /** True when the server cannot be reached; false when it answered with an error. */
  lost: boolean;
  /** The age of the oldest figure shown. */
  from: Date;
  retry: () => void;
}

/** Null while everything on the page is up to date. */
export function useStaleReads(): StaleReads | null {
  const client = useQueryClient();
  const subscribe = useCallback(
    (changed: () => void) => client.getQueryCache().subscribe(changed),
    [client],
  );
  const now = useSyncExternalStore(subscribe, () => snapshot(client));
  if (!now) return null;
  const [kind, from] = now.split(":");
  return {
    lost: kind === "lost",
    from: new Date(Number(from)),
    retry: () => void client.refetchQueries({ predicate: stale }),
  };
}
