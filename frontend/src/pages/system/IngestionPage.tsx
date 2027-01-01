import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import {
  type IngestionHealth,
  type Reject,
  fetchIngestionHealth,
  fetchRejects,
  testBroker,
} from "../../api/ingestion";
import { fetchSources } from "../../api/registry";
import { flatten, useScope } from "../../app/scope";
import { useMe } from "../../app/session";
import {
  HowTo,
  RecordLink,
  KeyValues,
  Kpis,
  PageHeader,
  Panel,
  Pill,
  Empty,
} from "../../components/ui";
import { OpsAlerts } from "../admin/OpsAlerts";
import { isAdministrator } from "../admin/adminModel";
import { ageText, skewText, sourceState, tagsInView } from "../admin/ingestionModel";
import { canEditRegistry } from "../registry/registryModel";
import { useUnmapped } from "../setup/setupModel";
import { RegisterSourceDialog, SourceActions } from "./RegisterSource";
import { formatDateTime, formatTime } from "../../app/format";
import { useFirstRows } from "../../components/useFirstRows";
import { unread } from "../../components/unread";
import {
  Count,
  FilterSearch,
  FilterSelect,
  FilterCheck,
  FilterBar,
} from "../../components/filters";

const REASON: Record<string, string> = {
  unregistered_tag: "Tag not registered",
  in_future: "More than 5 min in the future",
  too_old: "Older than the late-data window",
  no_value: "No value",
  malformed: "Message not readable",
  source_mismatch: "Source differs from the topic",
  not_stored: "Could not be stored",
};

const WAITING_SHOWN = 8;

function exportRejects(rows: Reject[]) {
  const lines = [
    ["received", "source", "transport", "tag", "sample time", "value", "reason", "detail"],
  ];
  for (const r of rows)
    lines.push([
      r.received_at,
      r.source,
      r.transport,
      r.tag ?? "",
      r.sample_ts ?? "",
      String(r.value ?? ""),
      r.reason,
      r.detail ?? "",
    ]);
  const text = lines.map((l) => l.map((c) => `"${c.replace(/"/g, '""')}"`).join(",")).join("\n");
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "reject-log.csv";
  a.click();
  URL.revokeObjectURL(url);
}

export function IngestionPage() {
  const health = useQuery({
    queryKey: ["ingestion", "health"],
    queryFn: ({ signal }) => fetchIngestionHealth(signal),
    refetchInterval: 30_000,
  });
  const unmapped = useUnmapped();
  const rejects = useQuery({
    queryKey: ["ingestion", "rejects"],
    queryFn: ({ signal }) => fetchRejects(signal),
  });
  const test = useMutation({ mutationFn: testBroker });
  const registered = useQuery({
    queryKey: ["gateway-sources"],
    queryFn: ({ signal }) => fetchSources(signal),
  });
  const me = useMe();
  const admin = isAdministrator(me.data);
  const [registering, setRegistering] = useState<string | null>(null);
  if (!health.data)
    return (
      <>
        <PageHeader title="Live data" />
        {admin && <OpsAlerts />}
        {unread([health])}
      </>
    );

  const h = health.data;
  const byCode = new Map((registered.data ?? []).map((x) => [x.code.toLowerCase(), x]));
  const edits = canEditRegistry(me.data);
  const received = new Set(h.sources.map((x) => x.source.toLowerCase()));
  const silent = (registered.data ?? []).filter((x) => !received.has(x.code.toLowerCase()));
  const now = h.checked_at;
  const perMinute = h.sources.reduce((a, s) => a + s.per_minute, 0);
  const expected = h.tags.reduce((a, t) => a + 60 / Math.max(1, t.interval_s), 0);
  const waiting = unmapped.data ?? [];

  return (
    <>
      <PageHeader
        title="Live data"
        actions={
          <>
            <HowTo title="Live data">
              A source is stale when nothing arrives for several scan intervals. A clock skew above
              60 s is flagged.
            </HowTo>
            {admin && (
              <button
                className="btn btn-s"
                type="button"
                disabled={test.isPending}
                onClick={() => test.mutate()}
              >
                {test.isPending ? "Testing…" : "Test broker connection"}
              </button>
            )}
          </>
        }
      />
      {admin && <OpsAlerts />}
      {test.data && (
        <p
          className="notice"
          role="status"
          style={{
            borderLeftColor: test.data.ok
              ? "var(--traverse-status-success-fg)"
              : "var(--traverse-status-warning-fg)",
          }}
        >
          {test.data.message}
        </p>
      )}
      <Kpis
        label="Ingestion"
        items={[
          {
            label: "Broker",
            value: (
              <span title={h.broker.url ?? "Set PMP_MQTT_URL to subscribe"}>
                {!h.broker.configured
                  ? "Not configured"
                  : h.broker.connected
                    ? "Connected"
                    : "Disconnected"}
              </span>
            ),
            tone:
              h.broker.configured && h.broker.connected && h.broker.tls !== false
                ? "info"
                : "warning",
          },
          {
            label: "Samples per minute",
            value: (
              <>
                {Math.round(perMinute).toLocaleString()}
                <small>of {Math.round(expected).toLocaleString()}</small>
              </>
            ),
          },
          { label: "Accepted, 24 h", value: h.accepted_24h.toLocaleString() },
          {
            label: "Rejected, 24 h",
            value: h.rejected_24h.toLocaleString(),
            tone: h.rejected_24h ? "warning" : undefined,
          },
          {
            label: "Unregistered tags",
            value: waiting.length,
            tone: waiting.length ? "warning" : undefined,
            to: "/setup/tags",
          },
        ]}
      />
      {h.broker.tls === false && (
        <p className="notice" style={{ borderLeftColor: "var(--traverse-status-warning-fg)" }}>
          The broker connection is not encrypted. Use mqtts:// on port 8883.
        </p>
      )}
      {h.results?.configured && (
        <Panel title="Results of other applications">
          <KeyValues
            cols={2}
            rows={[
              [
                "Kafka",
                <Pill key="s" tone={h.results.connected ? "success" : "warning"}>
                  {h.results.connected ? "Connected" : "Disconnected"}
                </Pill>,
              ],
              ["Servers", `${h.results.url}${h.results.tls ? "" : ", not encrypted"}`],
              ["Topics", h.results.topic],
              [
                "Last message",
                h.results.last_message_at
                  ? formatDateTime(new Date(h.results.last_message_at))
                  : "None yet",
              ],
              ...(h.results.last_error && !h.results.connected
                ? [["Last error", h.results.last_error] as [string, string]]
                : []),
            ]}
          />
        </Panel>
      )}
      <Panel
        title="Sources"
        actions={
          <span style={{ display: "inline-flex", gap: 12, alignItems: "center" }}>
            <span className="meta">Checked {formatTime(new Date(now))}</span>
            {edits && (
              <button className="btn btn-s" type="button" onClick={() => setRegistering("")}>
                Register a source
              </button>
            )}
          </span>
        }
      >
        <div className="tw">
          <table className="tb">
            <caption className="sr">Gateway sources</caption>
            <thead>
              <tr>
                <th>Source</th>
                <th>Name</th>
                <th>State</th>
                <th>Last received</th>
                <th className="num">Clock skew</th>
                <th className="num">Samples per min</th>
                <th className="num">Accepted</th>
                <th className="num">Rejected</th>
                {edits && <th aria-label="Actions" />}
              </tr>
            </thead>
            <tbody>
              {h.sources.map((s) => {
                const state = sourceState(s);
                const known = byCode.get(s.source.toLowerCase());
                return (
                  <tr key={s.source}>
                    <td title={s.topic ?? `${h.topic_prefix}/${s.source}/samples`}>
                      <b>{s.source}</b>
                    </td>
                    <td>{known?.name ?? <Pill tone="warning">Not registered</Pill>}</td>
                    <td>
                      <Pill tone={state.warn ? "warning" : "info"}>{state.text}</Pill>
                    </td>
                    <td>{ageText(s.last_received_at, now)}</td>
                    <td className="num">{skewText(s)}</td>
                    <td className="num">{Math.round(s.per_minute)}</td>
                    <td className="num">{s.accepted_total.toLocaleString()}</td>
                    <td className="num">{s.rejected_total.toLocaleString()}</td>
                    {edits && (
                      <td className="r">
                        {known ? (
                          <SourceActions source={known} />
                        ) : (
                          <button
                            className="btn btn-s"
                            type="button"
                            onClick={() => setRegistering(s.source)}
                          >
                            Register
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
              {silent.map((x) => (
                <tr key={x.code}>
                  <td>
                    <b>{x.code}</b>
                  </td>
                  <td>{x.name}</td>
                  <td colSpan={6}>
                    <Pill tone="neutral">Nothing received yet</Pill>
                  </td>
                  {edits && (
                    <td className="r">
                      <SourceActions source={x} />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {h.sources.length + silent.length === 0 && (
            <Empty>No source has sent anything yet.</Empty>
          )}
        </div>
      </Panel>
      {registering !== null && (
        <RegisterSourceDialog
          code={registering || undefined}
          onClose={() => setRegistering(null)}
        />
      )}
      {waiting.length > 0 && (
        <Panel
          title={`Unregistered tags (${waiting.length})`}
          actions={
            waiting.length > WAITING_SHOWN && (
              <Link className="btn btn-g btn-sm" to="/setup/tags">
                View all
              </Link>
            )
          }
        >
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Tag</th>
                  <th>Source</th>
                  <th>First seen</th>
                  <th className="num">Samples</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {waiting.slice(0, WAITING_SHOWN).map((u) => (
                  <tr key={`${u.source}/${u.source_name}`}>
                    <td>
                      <b>{u.source_name}</b>
                    </td>
                    <td>{u.source}</td>
                    <td>{formatDateTime(new Date(u.first_seen))}</td>
                    <td className="num">{u.count.toLocaleString()}</td>
                    <td className="r">
                      <Link to="/setup/tags">Register</Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
      <Panel
        title="Refused messages"
        actions={
          <button
            className="btn btn-s"
            type="button"
            disabled={!rejects.data?.length}
            onClick={() => exportRejects(rejects.data ?? [])}
          >
            Export CSV
          </button>
        }
      >
        {!rejects.data ? (
          unread([rejects], 3)
        ) : rejects.data.length === 0 ? (
          <Empty>Nothing refused.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Reason</th>
                  <th>Tag</th>
                  <th>Detail</th>
                </tr>
              </thead>
              <tbody>
                {(rejects.data ?? []).slice(0, 8).map((r, i) => (
                  <tr key={i}>
                    <td>{formatDateTime(new Date(r.received_at))}</td>
                    <td>{REASON[r.reason] ?? r.reason.replace(/_/g, " ")}</td>
                    <td>{r.tag || r.source}</td>
                    <td className="wn">
                      {[r.value, r.detail].filter((x) => x !== null && x !== "").join(", ") || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      <TagList health={h} />
    </>
  );
}

/** Every registered tag with its newest sample; drawn in parts, for there are thousands. */
function TagList({ health: h }: { health: IngestionHealth }) {
  const { tree } = useScope();
  const [source, setSource] = useState("");
  const [text, setText] = useState("");
  const [staleOnly, setStaleOnly] = useState(false);
  const assetIds = useMemo(() => new Map(flatten(tree).map((n) => [n.code, n.id])), [tree]);
  const tags = tagsInView(h, source, staleOnly, text);
  const list = useFirstRows(tags);
  return (
    <Panel title="Tags">
      <FilterBar end={<Count shown={tags.length} of={h.tags.length} what="tags" />}>
        <FilterSearch
          label="Tag or asset"
          placeholder="Tag or asset"
          value={text}
          onChange={setText}
        />
        <FilterSelect
          label="Source"
          value={source}
          options={h.sources.map((s) => s.source)}
          onChange={setSource}
        />
        <FilterCheck label="Stale only" checked={staleOnly} onChange={setStaleOnly} />
      </FilterBar>
      <div className="tw">
        <table className="tb">
          <caption className="sr">Tags and their newest sample</caption>
          <thead>
            <tr>
              <th>Tag</th>
              <th>Equipment</th>
              <th>Source</th>
              <th style={{ textAlign: "right" }}>Scan interval</th>
              <th>Newest sample</th>
            </tr>
          </thead>
          <tbody>
            {list.shown.map((t) => {
              const id = assetIds.get(t.asset_code);
              return (
                <tr key={t.tag_id}>
                  <td>{t.source_name}</td>
                  <td>
                    {id ? (
                      <RecordLink to={`/assets/${id}`}>{t.asset_code}</RecordLink>
                    ) : (
                      t.asset_code
                    )}
                  </td>
                  <td>{t.source}</td>
                  <td className="num" style={{ textAlign: "right" }}>
                    {t.interval_s} s
                  </td>
                  <td>
                    {t.stale ? (
                      <Pill tone="warning">Stale, {ageText(t.last_sample_ts, h.checked_at)}</Pill>
                    ) : (
                      ageText(t.last_sample_ts, h.checked_at)
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {tags.length === 0 && <Empty>No tags match these filters.</Empty>}
      </div>
      {list.more}
    </Panel>
  );
}
