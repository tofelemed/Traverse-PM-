import { useEffect, useState } from "react";

import { STALE_AFTER_MS } from "../app/data";
import { formatDateTime } from "../app/format";
import { useLive } from "../app/liveContext";

function age(ms: number): string {
  const minutes = Math.round(ms / 60_000);
  if (minutes < 120) return `${minutes} min`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} h` : `${Math.round(hours / 24)} days`;
}

/**
 * Says so when scoring has stopped (no gateway data, or the worker down), on every page that
 * shows a state: otherwise what it shows reads as the present, or every machine turns Unknown
 * and every sensor fails with no word of the one cause. Everyone sees it; the cause itself is on Live data.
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
      <b>Scoring has stopped.</b> Health is as of {formatDateTime(lastCycle)},{" "}
      {age(now - lastCycle.getTime())} ago. An administrator can see the cause on Live data.
    </p>
  );
}
