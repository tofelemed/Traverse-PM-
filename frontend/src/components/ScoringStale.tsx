import { useEffect, useState } from "react";

import { formatDateTime } from "../app/format";
import { useLive } from "../app/liveContext";

/** Ten cycles of 60 s with no new score: scoring has stopped, not just paused for a cycle. */
export const STALE_AFTER_MS = 10 * 60_000;

function age(ms: number): string {
  const minutes = Math.round(ms / 60_000);
  if (minutes < 120) return `${minutes} min`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} h` : `${Math.round(hours / 24)} days`;
}

/**
 * Says so when scoring has stopped (no gateway data, or the worker down), on the screens
 * operators watch: otherwise every machine turns Unknown and every sensor fails with no word
 * of the one cause. Everyone sees it; the cause itself is on Live data.
 */
export function ScoringStale() {
  const { lastCycle } = useLive();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  if (!lastCycle || now - lastCycle.getTime() < STALE_AFTER_MS) return null;
  return (
    <p className="notice warn" role="alert">
      <b>Scoring has stopped.</b> The last cycle was at {formatDateTime(lastCycle)},{" "}
      {age(now - lastCycle.getTime())} ago, so the health shown is as of then. Usually the gateways
      have stopped sending data or the scoring service is down: a model engineer or administrator
      can see which on Live data.
    </p>
  );
}
