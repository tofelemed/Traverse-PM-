import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useState, useSyncExternalStore } from "react";

import { fetchFleetKpis } from "../api/fleet";
import { API_BASE, sessionEnded } from "../api/client";
import { INVALIDATES, LiveContext, type LiveStatus, useAnnounce } from "./liveContext";
import { ME_KEY } from "./queryClient";

const BATCH_MS = 1000; // many alerts change in the same second: read them once
const SETTLED_MS = 10_000; // a cycle of many models takes some seconds: read it once, at its end
/** The server sends something at least every 15 s; a longer silence is a dead connection, which
 * the browser does not notice by itself (a cable pulled, a Wi-Fi handover). */
const SILENCE_MS = 45_000;
const FIRST_POLL_MS = 5_000;
const POLL_MS = 30_000;

interface StreamEvent {
  type: string;
  ts?: string;
  state?: string;
  severity?: string;
  priority?: string | null;
}

/**
 * The live event stream (ARC §7.4, plan 5.3) for the whole app: each event marks the
 * affected cached reads stale so the screens refetch them; after a reconnect everything is
 * read again, because events sent while the stream was down are not replayed. While it is down
 * the figures are read every 30 s instead, so a page never stands still unnoticed: either it
 * is up to date, or the reads fail and ConnectionNotice says so. A new alert is announced to
 * screen readers. `session.ended` sends the user to sign-in. A page nobody sees reads nothing:
 * what changed meanwhile is read when it is looked at again.
 */
export function LiveEvents({ children }: { children: ReactNode }) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const [status, setStatus] = useState<LiveStatus>("connecting");
  const [streamCycle, setStreamCycle] = useState<Date | null>(null);
  const ended = useSyncExternalStore(sessionEnded.subscribe, sessionEnded.get);

  const kpis = useQuery({
    queryKey: ["fleet", "kpis"],
    queryFn: ({ signal }) => fetchFleetKpis(signal),
  });
  const kpiCycle = kpis.data?.last_cycle ? new Date(kpis.data.last_cycle) : null;

  useEffect(() => {
    if (ended) return; // opened again after the next sign-in
    let source: EventSource | null = null;
    let lostConnection = false;
    let closed = false;
    let poll: number | undefined;
    let silence: number | undefined;

    const refresh = () =>
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== ME_KEY[0] });

    function lost() {
      if (lostConnection) return;
      lostConnection = true;
      const again = () => {
        refresh();
        poll = window.setTimeout(again, POLL_MS);
      };
      poll = window.setTimeout(again, FIRST_POLL_MS);
    }

    /** Called with everything the stream sends. */
    function heard() {
      window.clearTimeout(silence);
      silence = window.setTimeout(() => {
        source?.close();
        setStatus("offline");
        lost();
        connect();
      }, SILENCE_MS);
    }

    // Reads to make stale, with the time by which at the latest. An event never puts off
    // what an earlier one asked for.
    const pending = new Map<string, { at: number; latest: number }>();
    let timer: number | undefined;

    function flush() {
      if (document.hidden) return; // kept until `visibilitychange`
      const now = performance.now();
      const due = [...pending].filter(([, p]) => p.at <= now).map(([domain]) => domain);
      due.forEach((d) => pending.delete(d));
      if (due.length)
        void client.invalidateQueries({
          predicate: (query) => due.includes(String(query.queryKey[0])),
        });
      wait();
    }

    function wait() {
      window.clearTimeout(timer);
      if (!pending.size) return;
      const next = Math.min(...[...pending.values()].map((p) => p.at));
      timer = window.setTimeout(flush, Math.max(0, next - performance.now()));
    }

    function schedule(domains: readonly string[], settled: boolean) {
      const at = performance.now() + BATCH_MS;
      for (const d of domains) {
        const before = pending.get(d);
        const latest = Math.min(before?.latest ?? Infinity, settled ? at + SETTLED_MS : at);
        pending.set(d, { at: Math.min(at, latest), latest });
      }
      wait();
    }

    function seen() {
      if (document.hidden) return;
      for (const p of pending.values()) p.at = 0;
      flush();
    }
    document.addEventListener("visibilitychange", seen);

    function handle(type: string, raw: string) {
      heard();
      let event: StreamEvent;
      try {
        event = JSON.parse(raw) as StreamEvent;
      } catch {
        return;
      }
      if (type === "session.ended") {
        closed = true;
        window.clearTimeout(silence);
        source?.close();
        client.setQueryData(ME_KEY, null);
        return;
      }
      if (type === "score.updated" && event.ts) {
        const ts = new Date(event.ts);
        setStreamCycle((previous) => (previous && previous > ts ? previous : ts));
      }
      if (type === "alert.changed" && event.state === "Active-Unacknowledged") {
        announce(
          `New ${event.severity ?? ""} alert${event.priority ? `, priority ${event.priority}` : ""}`.trim(),
        );
      }
      const stale = INVALIDATES[type];
      if (stale?.settled) schedule(stale.settled, true);
      if (stale?.now) schedule(stale.now, false);
    }

    function connect() {
      source = new EventSource(`${API_BASE}/events`, { withCredentials: true });
      source.onopen = () => {
        setStatus("live");
        heard();
        window.clearTimeout(poll);
        if (lostConnection) {
          lostConnection = false;
          refresh();
        }
      };
      source.onerror = () => {
        if (closed) return;
        window.clearTimeout(silence);
        lost();
        // EventSource retries by itself while the connection is CONNECTING; a CLOSED
        // stream (an HTTP error such as 401) is retried here after a pause.
        setStatus(source?.readyState === EventSource.CLOSED ? "offline" : "connecting");
        if (source?.readyState === EventSource.CLOSED) {
          window.setTimeout(() => {
            if (!closed) {
              void client.invalidateQueries({ queryKey: ME_KEY });
              connect();
            }
          }, 5000);
        }
      };
      for (const type of [...Object.keys(INVALIDATES), "ping", "session.ended"]) {
        source.addEventListener(type, (message: MessageEvent<string>) =>
          handle(type, message.data),
        );
      }
    }

    connect();
    return () => {
      closed = true;
      source?.close();
      document.removeEventListener("visibilitychange", seen);
      [timer, poll, silence].forEach((t) => window.clearTimeout(t));
    };
  }, [client, announce, ended]);

  const lastCycle = streamCycle && (!kpiCycle || streamCycle > kpiCycle) ? streamCycle : kpiCycle;
  return <LiveContext.Provider value={{ status, lastCycle }}>{children}</LiveContext.Provider>;
}
