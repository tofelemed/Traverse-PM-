import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchAlerts } from "../../api/alerts";
import type { Alert } from "../../api/types";
import { formatDateTime, formatDuration } from "../../app/format";
import { useScope } from "../../app/scope";
import { alertState } from "../../app/words";
import { Reads } from "../../components/Reads";
import { ShowMore } from "../../components/ShowMore";
import { Count } from "../../components/filters";
import { Badge, Empty, Icon, Pill, RecordLink } from "../../components/ui";
import { JudgeDialog } from "./AlertDialogs";
import { ruleText } from "./alertsModel";

/** Alerts that ended without a case: until someone judges them, the false-alert rate cannot
 * count them. */
export function ToJudge({ onDetails }: { onDetails: (id: number) => void }) {
  const scope = useScope();
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [judging, setJudging] = useState(false);
  const asset = scope.node?.code;
  const list = useInfiniteQuery({
    queryKey: ["alerts", "to-judge", asset ?? null],
    queryFn: ({ pageParam, signal }) =>
      fetchAlerts({ asset, toJudge: true, sort: "newest", cursor: pageParam, limit: 100 }, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
    enabled: !!scope.read.data,
  });
  const rows = list.data?.pages.flatMap((p) => p.items) ?? [];
  const chosen = rows.filter((a) => selected.has(a.id));
  const all = rows.length > 0 && chosen.length === rows.length;
  const toggle = (id: number) => {
    const next = new Set(selected);
    if (!next.delete(id)) next.add(id);
    setSelected(next);
  };
  return (
    <section className="pnl" aria-label="Alerts to judge">
      <div
        className={`fbar${chosen.length ? " batch" : ""}`}
        role="group"
        aria-label="Actions for the selected alerts"
      >
        {chosen.length > 0 ? (
          <>
            <b className="num">{chosen.length} selected</b>
            <button className="btn btn-p" type="button" onClick={() => setJudging(true)}>
              Judge
            </button>
            <button className="btn btn-g" type="button" onClick={() => setSelected(new Set())}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <span className="sec s13">Select the alerts that had the same cause.</span>
            <span className="grow" />
            <Count shown={`${rows.length}${list.hasNextPage ? "+" : ""}`} what="to judge" />
          </>
        )}
      </div>
      <Reads of={[list, scope.read]}>
        <div className={`tw${list.isPlaceholderData ? " busy" : ""}`}>
          <table className="tb">
            <caption className="sr">Alerts that ended without a case, newest first</caption>
            <thead>
              <tr>
                <th style={{ width: 32 }}>
                  <input
                    type="checkbox"
                    aria-label="Select all alerts shown"
                    checked={all}
                    disabled={rows.length === 0}
                    onChange={() => setSelected(all ? new Set() : new Set(rows.map((a) => a.id)))}
                  />
                </th>
                <th>Priority</th>
                <th>Equipment</th>
                <th>Rule</th>
                <th>Raised</th>
                <th className="r">Lasted</th>
                <th>State</th>
                <th>
                  <span className="sr">Details</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((a) => (
                <tr key={a.id}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Select alert A-${a.id}`}
                      checked={selected.has(a.id)}
                      onChange={() => toggle(a.id)}
                    />
                  </td>
                  <td>
                    <Badge>{a.priority ?? "—"}</Badge>
                  </td>
                  <td>
                    <RecordLink to={`/assets/${a.asset_id}?alert=${a.id}`}>
                      {a.asset_code}
                    </RecordLink>
                  </td>
                  <td className="nm">{ruleText(a)}</td>
                  <td>{formatDateTime(new Date(a.raised_at))}</td>
                  <td className="r num">{lasted(a)}</td>
                  <td className="nm">
                    <Pill tone={alertState(a.state).tone}>{alertState(a.state).label}</Pill>
                  </td>
                  <td className="r">
                    <button
                      className="iconbtn"
                      type="button"
                      aria-label={`Details of alert A-${a.id}`}
                      title="Details"
                      onClick={() => onDetails(a.id)}
                    >
                      <Icon d="M9 6l6 6-6 6" size={16} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <Empty>Every alert that ended has been judged.</Empty>}
        </div>
        {list.hasNextPage && (
          <ShowMore
            shown={rows.length}
            pending={list.isFetchingNextPage}
            onClick={() => void list.fetchNextPage()}
          />
        )}
      </Reads>
      {judging && (
        <JudgeDialog
          alerts={chosen}
          onClose={(done) => {
            setJudging(false);
            if (done) setSelected(new Set());
          }}
        />
      )}
    </section>
  );
}

function lasted(a: Alert): string {
  const end = a.cleared_at ?? a.closed_at;
  return end ? formatDuration(Date.parse(end) - Date.parse(a.raised_at)) : "—";
}
