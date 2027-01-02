import { useState } from "react";

import { ApiError } from "../api/client";

/**
 * What a record held when the person began to change it. It is sent with the change, so that
 * the server refuses to replace what someone else has saved since. That is said once: saving
 * again then replaces it.
 */
export function useSeen<T>(first: T) {
  const [seen, setSeen] = useState<T | undefined>(first);
  const onError = (error: unknown) => {
    if (error instanceof ApiError && error.problem.code === "changed_meanwhile") setSeen(undefined);
  };
  return { seen, onError };
}

/** The fields of a form that differ from what the record held. */
export function changesTo<T extends object>(record: T, next: Partial<T>): Partial<T> {
  const keys = Object.keys(next) as (keyof T)[];
  return Object.fromEntries(
    keys
      .filter((k) => JSON.stringify(next[k]) !== JSON.stringify(record[k]))
      .map((k) => [k, next[k]]),
  ) as Partial<T>;
}

/** What the record held in the fields that are changed. */
export function heldIn<T extends object>(
  seen: T | undefined,
  changes: Partial<T>,
): Partial<T> | undefined {
  if (!seen) return undefined;
  const keys = Object.keys(changes) as (keyof T)[];
  return Object.fromEntries(keys.map((k) => [k, seen[k]])) as Partial<T>;
}
