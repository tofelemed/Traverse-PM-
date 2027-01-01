import { type ReactNode, createElement } from "react";

import { Reads } from "./Reads";
import { type Read, failedReads } from "./readState";

/** For a page that returns early: what to show until all of it is read, then null. */
export function unread(of: readonly Read[], rows = 6): ReactNode {
  const waiting = of.some((r) => r.isLoading) || failedReads(of).length > 0;
  return waiting ? createElement(Reads, { of, rows, children: null }) : null;
}
