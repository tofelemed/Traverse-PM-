import { useQuery, useQueryClient } from "@tanstack/react-query";

import { type Outage, fetchOutages } from "../api/outages";
import { formatDateTime } from "./format";
import { useAnnounce } from "./liveContext";

const DAY = 86_400_000;
const MAX_DAYS = 90; // as the server has them (pmp.registry.outages)
const MAX_LATE = DAY;

/** Every current and coming outage the user may see. */
export function useOutages() {
  return useQuery({
    queryKey: ["outages", "all"],
    queryFn: ({ signal }) => fetchOutages({}, signal),
  });
}

/** Those that one asset is in; `since` also brings back the ones that ended after it. */
export function useOutagesOver(assetId: number | undefined, since?: string) {
  return useQuery({
    queryKey: ["outages", "over", assetId, since ?? null],
    queryFn: ({ signal }) => fetchOutages({ over: assetId!, since }, signal),
    enabled: assetId !== undefined,
  });
}

/** An outage decides what state the equipment shows and which alerts are held. */
export function useOutagesChanged() {
  const client = useQueryClient();
  const announce = useAnnounce();
  return async (said: string) => {
    await client.invalidateQueries({ queryKey: ["outages"] });
    for (const key of ["assets", "fleet", "alerts", "models", "cases", "reports"])
      void client.invalidateQueries({ queryKey: [key] });
    announce(said);
  };
}

export const underWay = (o: Outage, now = Date.now()) =>
  Date.parse(o.start_at) <= now && Date.parse(o.end_at) > now;

/** The outage an asset is in now, to the end of the last one that follows without a gap; or
 * else its next one. */
export function outageLine(
  outages: readonly Outage[],
  now = Date.now(),
): { current: boolean; text: string } | null {
  const at = (ms: number) => formatDateTime(new Date(ms));
  const sorted = [...outages].sort((a, b) => Date.parse(a.start_at) - Date.parse(b.start_at));
  const current = sorted.filter((o) => underWay(o, now));
  if (current.length) {
    const until = sorted.reduce(
      (end, o) => (Date.parse(o.start_at) <= end ? Math.max(end, Date.parse(o.end_at)) : end),
      Math.max(...current.map((o) => Date.parse(o.end_at))),
    );
    return { current: true, text: `Planned outage until ${at(until)}` };
  }
  const next = sorted.find((o) => Date.parse(o.start_at) > now);
  if (!next) return null;
  const [from, to] = [Date.parse(next.start_at), Date.parse(next.end_at)];
  return { current: false, text: `Planned outage ${at(from)} to ${at(to)}` };
}

/** What is wrong with a planned outage, by field; empty when it can be saved. */
export function outageProblems(
  o: { start: Date; end: Date; reason: string },
  now = Date.now(),
): Partial<Record<"start" | "end" | "reason", string>> {
  const [start, end] = [o.start.getTime(), o.end.getTime()];
  const out: ReturnType<typeof outageProblems> = {};
  if (Number.isNaN(start)) out.start = "Enter when the outage starts.";
  else if (now - start > MAX_LATE) out.start = "The start is more than 24 hours ago.";
  if (Number.isNaN(end)) out.end = "Enter the planned end.";
  else if (end <= start) out.end = "The outage ends before it starts.";
  else if (end <= now) out.end = "The planned end has passed.";
  else if (end - start > MAX_DAYS * DAY) out.end = `An outage lasts at most ${MAX_DAYS} days.`;
  if (!o.reason.trim()) out.reason = "Enter the reason.";
  return out;
}

/** What is wrong with a later end for an outage that is planned already. */
export function extensionProblem(o: Outage, end: Date): string | null {
  const at = end.getTime();
  if (Number.isNaN(at)) return "Enter the planned end.";
  if (at <= Date.parse(o.end_at)) return "The new end must be later.";
  if (at - Date.parse(o.start_at) > MAX_DAYS * DAY)
    return `An outage lasts at most ${MAX_DAYS} days.`;
  return null;
}
