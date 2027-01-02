import { createContext, useContext } from "react";

export type LiveStatus = "connecting" | "live" | "offline";

export interface LiveState {
  status: LiveStatus;
  /** The newest scoring cycle seen (from the stream, or the fleet figures before that). */
  lastCycle: Date | null;
}

export const LiveContext = createContext<LiveState>({ status: "connecting", lastCycle: null });

export function useLive(): LiveState {
  return useContext(LiveContext);
}

/** Polite screen-reader announcements (WCAG 4.1.3, PDS §8). */
export const AnnounceContext = createContext<(message: string) => void>(() => undefined);

export function useAnnounce(): (message: string) => void {
  return useContext(AnnounceContext);
}

/**
 * Which cached reads an event makes stale, by the first part of their query keys. `now`: read
 * again within a second. `settled`: once the events stop coming, as when all models of a cycle
 * have been scored, and at the latest after ten seconds.
 */
export const INVALIDATES: Record<string, { now?: readonly string[]; settled?: readonly string[] }> =
  {
    "score.updated": {
      settled: ["fleet", "assets", "models", "scores", "health", "sensors", "outages"],
    },
    "alert.changed": { now: ["alerts", "fleet", "assets", "models"] },
    // Closing a case may leave a maintenance entry.
    "case.changed": { now: ["cases", "alerts", "maintenance"] },
    "job.progress": { now: ["jobs"], settled: ["models"] },
  };
