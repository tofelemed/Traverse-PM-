import { sentence } from "../../app/sentence";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Fragment, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  type AuditQuery,
  auditCsvUrl,
  fetchAuditEntities,
  fetchAuditPage,
  fetchUsers,
} from "../../api/admin";
import { PageHeader, Panel, ICONS, Empty, Icon } from "../../components/ui";
import { changedFields } from "../admin/adminModel";
import { useDebounced } from "../../app/useDebounced";
import { formatDateTime, fromZoneInput } from "../../app/format";
import { FilterSelect, FilterBar, FilterDate, FilterSearch } from "../../components/filters";
import { ShowMore } from "../../components/ShowMore";
import { unread } from "../../components/unread";

const stamp = (iso: string) => formatDateTime(new Date(iso));
const words = (s: string) => s.replace(/[._]/g, " ");
const FILTERS = ["from", "to", "user", "entity", "id"] as const;
type Filters = Record<(typeof FILTERS)[number], string>;
const NONE: Filters = { from: "", to: "", user: "", entity: "", id: "" };
const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

export function AuditPage() {
  const entities = useQuery({
    queryKey: ["audit", "entities"],
    queryFn: ({ signal }) => fetchAuditEntities(signal),
  });
  const users = useQuery({
    queryKey: ["users"],
    queryFn: ({ signal }) => fetchUsers(signal),
    retry: false,
  });
  const [params, setParams] = useSearchParams();
  const filter = Object.fromEntries(FILTERS.map((f) => [f, params.get(f) ?? ""])) as Filters;
  const setFilter = (change: Partial<Filters>) =>
    setParams(
      (now) => {
        for (const [key, value] of Object.entries(change)) {
          if (value) now.set(key, value);
          else now.delete(key);
        }
        return now;
      },
      { replace: true },
    );
  // Cases and alerts are known by a number, C-0010 or A-43.
  const id = useDebounced(filter.id.trim().replace(/^[AC]-0*(?=\d)/i, ""));
  const query = useMemo<AuditQuery>(
    () => ({
      from: filter.from ? fromZoneInput(`${filter.from}T00:00`).toISOString() : undefined,
      to: filter.to ? fromZoneInput(`${filter.to}T23:59:59`).toISOString() : undefined,
      user_id: filter.user ? Number(filter.user) : undefined,
      entity: filter.entity || undefined,
      entity_id: id || undefined,
    }),
    [filter.from, filter.to, filter.user, filter.entity, id],
  );
  const [open, setOpen] = useState<number | null>(null);
  const pages = useInfiniteQuery({
    queryKey: ["audit", query],
    queryFn: ({ pageParam, signal }) => fetchAuditPage(query, pageParam, signal),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => last.next_cursor,
  });
  const who = (id: number | null, actor: string) =>
    id === null
      ? actor === "system"
        ? "System"
        : actor
      : (users.data?.find((u) => u.id === id)?.display_name ?? `User ${id}`);
  const rows = pages.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <>
      <PageHeader title="Audit log" />
      <Panel>
        <FilterBar
          end={
            <a className="btn btn-s" href={auditCsvUrl(query)}>
              Export CSV
            </a>
          }
          onClear={Object.values(filter).some(Boolean) && (() => setFilter(NONE))}
        >
          <FilterDate label="From" value={filter.from} onChange={(from) => setFilter({ from })} />
          <FilterDate label="To" value={filter.to} onChange={(to) => setFilter({ to })} />
          <FilterSelect
            label="User"
            value={filter.user}
            options={(users.data ?? []).map((u) => ({
              value: String(u.id),
              label: u.display_name,
            }))}
            onChange={(user) => setFilter({ user })}
          />
          <FilterSelect
            label="Record"
            value={filter.entity}
            options={(entities.data ?? []).map((e) => ({ value: e, label: sentence(e) }))}
            onChange={(entity) => setFilter({ entity })}
          />
          <FilterSearch
            label="Record ID"
            placeholder="Record ID"
            value={filter.id}
            onChange={(id) => setFilter({ id })}
          />
        </FilterBar>
        {!pages.data ? (
          unread([pages], 3)
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th style={{ width: 32 }} />
                  <th>Time</th>
                  <th>Who</th>
                  <th>Record</th>
                  <th>Action</th>
                  <th>Fields changed</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((e) => {
                  const on = open === e.id;
                  const fields = changedFields(e);
                  return (
                    <Fragment key={e.id}>
                      <tr className={on ? "on" : undefined}>
                        <td>
                          <button
                            className="iconbtn"
                            type="button"
                            aria-expanded={on}
                            aria-label={on ? "Hide the change" : "Show the change"}
                            onClick={() => setOpen(on ? null : e.id)}
                          >
                            <Icon d={on ? ICONS.chevron : ICONS.forward} size={16} />
                          </button>
                        </td>
                        <td>{stamp(e.ts)}</td>
                        <td>{who(e.user_id, e.actor_type)}</td>
                        <td>
                          {sentence(e.entity)}{" "}
                          <button
                            className="idc"
                            type="button"
                            title="Show only the changes of this record"
                            onClick={() => setFilter({ entity: e.entity, id: e.entity_id })}
                          >
                            {e.name}
                          </button>
                        </td>
                        <td>{sentence(e.action)}</td>
                        <td className="sec wn">{fields.map(words).join(", ")}</td>
                      </tr>
                      {on && (
                        <tr>
                          <td />
                          <td colSpan={5}>
                            <div className="half" style={{ padding: "8px 0" }}>
                              {(["before", "after"] as const).map((side) => (
                                <div key={side}>
                                  <span className="cap">{side}</span>
                                  <pre
                                    className="mono"
                                    style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}
                                  >
                                    {(fields.length ? fields : Object.keys(e[side] ?? {}))
                                      .map((k) => `${k}: ${show(e[side]?.[k] ?? "")}`)
                                      .join("\n") || "nothing"}
                                  </pre>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
            {rows.length === 0 && <Empty>No changes match.</Empty>}
            {pages.hasNextPage && (
              <ShowMore
                shown={rows.length}
                pending={pages.isFetchingNextPage}
                onClick={() => void pages.fetchNextPage()}
              />
            )}
          </div>
        )}
      </Panel>
    </>
  );
}
