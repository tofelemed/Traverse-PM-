import { sentence } from "../../app/sentence";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Fragment, useMemo, useState } from "react";

import {
  type AuditQuery,
  auditCsvUrl,
  fetchAuditEntities,
  fetchAuditPage,
  fetchUsers,
} from "../../api/admin";
import { errorMessages } from "../../api/client";
import { Loading, PageHeader, Panel, Problems, ICONS, Empty, Icon } from "../../components/ui";
import { changedFields } from "../admin/adminModel";
import { useDebounced } from "../../app/useDebounced";
import { formatDateTime } from "../../app/format";
import { FilterSelect, FilterBar, FilterDate, FilterSearch } from "../../components/filters";

const stamp = (iso: string) => formatDateTime(new Date(iso));
const words = (s: string) => s.replace(/[._]/g, " ");
const NONE = { from: "", to: "", user: "", entity: "", entityId: "" };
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
  const [filter, setFilter] = useState(NONE);
  const id = useDebounced(filter.entityId.trim());
  const query = useMemo<AuditQuery>(
    () => ({
      from: filter.from ? new Date(filter.from).toISOString() : undefined,
      to: filter.to ? new Date(`${filter.to}T23:59:59`).toISOString() : undefined,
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
          <FilterDate
            label="From"
            value={filter.from}
            onChange={(from) => setFilter({ ...filter, from })}
          />
          <FilterDate
            label="To"
            value={filter.to}
            onChange={(to) => setFilter({ ...filter, to })}
          />
          <FilterSelect
            label="User"
            value={filter.user}
            options={(users.data ?? []).map((u) => ({
              value: String(u.id),
              label: u.display_name,
            }))}
            onChange={(user) => setFilter({ ...filter, user })}
          />
          <FilterSelect
            label="Record"
            value={filter.entity}
            options={(entities.data ?? []).map((e) => ({ value: e, label: sentence(e) }))}
            onChange={(entity) => setFilter({ ...filter, entity })}
          />
          <FilterSearch
            label="Record ID"
            placeholder="Record ID"
            value={filter.entityId}
            onChange={(entityId) => setFilter({ ...filter, entityId })}
          />
        </FilterBar>
        {pages.isPending ? (
          <Loading what="the audit log" />
        ) : pages.isError ? (
          <Problems messages={errorMessages(pages.error)} />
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
                          {sentence(e.entity)} {e.entity_id}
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
              <button
                className="btn btn-s"
                type="button"
                style={{ marginTop: 12 }}
                disabled={pages.isFetchingNextPage}
                onClick={() => void pages.fetchNextPage()}
              >
                Show older changes
              </button>
            )}
          </div>
        )}
      </Panel>
    </>
  );
}
