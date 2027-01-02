import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";

import type { ModelSummary } from "../../api/types";
import { useModels } from "../../app/data";
import { formatDate, formatDi, formatIso } from "../../app/format";
import { settlingText } from "../../app/words";
import { Count, FilterBar, FilterSearch, FilterSelect } from "../../components/filters";
import { StatusChip } from "../../components/StatusChip";
import { useRowKeys } from "../../components/tableKeys";
import { Empty, Panel, Pill, RecordLink } from "../../components/ui";
import { ApplyTemplate } from "./ApplyTemplate";
import { LifecycleActions } from "./LifecycleActions";
import { algorithmName } from "./algorithmName";
import { known } from "../../components/readState";
import { unread } from "../../components/unread";
import { alertRate } from "./modelsModel";

const runtimeOf = (m: ModelSummary) => m.runtime?.status ?? "Not scored yet";

/**
 * SCR-10 Model management (PDS §4.8, FR-MOD-07): every model with the version in service,
 * its runtime status, its alert rate, and the lifecycle actions.
 */
export function ModelsPage() {
  const rowKeys = useRowKeys();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const status = params.get("status") ?? "";
  const algorithm = params.get("algorithm") ?? "";
  const models = useModels();
  const all = useMemo(() => models.data ?? [], [models.data]);
  const versionOf = (m: ModelSummary) => m.in_service ?? m.latest;
  const rows = useMemo(
    () =>
      all
        .filter(
          (m) =>
            (!status || runtimeOf(m) === status) &&
            (!algorithm || versionOf(m).algorithm === algorithm) &&
            `${m.asset_code} / ${m.name}`.toLowerCase().includes(q.trim().toLowerCase()),
        )
        .sort((a, b) => a.asset_code.localeCompare(b.asset_code) || a.name.localeCompare(b.name)),
    [all, status, algorithm, q],
  );
  const set = (changes: Record<string, string>) =>
    setParams(
      (c) => {
        const p = new URLSearchParams(c);
        for (const [k, v] of Object.entries(changes)) {
          if (v) p.set(k, v);
          else p.delete(k);
        }
        return p;
      },
      { replace: true },
    );

  return (
    <>
      {params.get("apply") === "template" && <ApplyTemplate onClose={() => set({ apply: "" })} />}
      <Panel>
        <FilterBar
          end={<Count shown={known(models, rows.length)} of={all.length} what="models" />}
          onClear={(q || status || algorithm) && (() => set({ q: "", status: "", algorithm: "" }))}
        >
          <FilterSearch placeholder="Equipment" value={q} onChange={(v) => set({ q: v })} />
          <FilterSelect
            label="Runtime"
            value={status}
            options={[...new Set(all.map(runtimeOf))].sort()}
            onChange={(v) => set({ status: v })}
          />
          <FilterSelect
            label="Algorithm"
            value={algorithm}
            options={[...new Set(all.map((m) => versionOf(m).algorithm))]
              .sort()
              .map((a) => ({ value: a, label: algorithmName(a) }))}
            onChange={(v) => set({ algorithm: v })}
          />
        </FilterBar>
        {!models.data ? (
          unread([models])
        ) : rows.length === 0 ? (
          <Empty>{all.length ? "No model matches these filters." : "No models yet."}</Empty>
        ) : (
          <div className="tw">
            <table ref={rowKeys} className="tb">
              <thead>
                <tr>
                  <th scope="col">Model</th>
                  <th scope="col">In service</th>
                  <th scope="col">Algorithm</th>
                  <th scope="col">Runtime</th>
                  <th scope="col">Condition</th>
                  <th scope="col" className="num">
                    DI
                  </th>
                  <th scope="col" className="num">
                    Alerts per week
                  </th>
                  <th scope="col">To do</th>
                  <th scope="col" aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {rows.map((m) => (
                  <Row key={m.id} m={m} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}

function Row({ m }: { m: ModelSummary }) {
  const current = m.in_service;
  const since = current?.status_changed_at ?? current?.created_at;
  return (
    <tr>
      <td>
        <RecordLink to={`/models/${m.id}/versions/${current?.version ?? m.latest.version}`}>
          {m.asset_code} / {m.name}
        </RecordLink>
      </td>
      <td>
        {current ? (
          <>
            v{current.version}
            {current.status !== "Deployed" && `, ${current.status.toLowerCase()}`}{" "}
            {since && (
              <time className="sec" dateTime={since} title={formatIso(new Date(since))}>
                since {formatDate(new Date(since))}
              </time>
            )}
          </>
        ) : (
          <span className="sec">None</span>
        )}
      </td>
      <td>{algorithmName((current ?? m.latest).algorithm)}</td>
      <td>
        <Pill tone={m.runtime?.status === "Running" ? "info" : "unknown"}>
          {m.runtime?.settling_until ? settlingText(m.runtime.settling_until) : runtimeOf(m)}
        </Pill>
      </td>
      <td>{m.runtime ? <StatusChip kind="band" value={m.runtime.band} size="s" /> : "—"}</td>
      <td className="num">{formatDi(m.runtime?.di)}</td>
      <td className="num" title={`${m.alerts_30d} raised in the last 30 days`}>
        {alertRate(m.alerts_30d)}
      </td>
      <td>
        <ToDo m={m} />
      </td>
      <td className="r">
        <LifecycleActions model={m} />
      </td>
    </tr>
  );
}

/** What the model waits for: one item, the most pressing. */
function ToDo({ m }: { m: ModelSummary }) {
  if (m.limits_requested && m.in_service)
    return (
      <Link to={`/models/${m.id}/versions/${m.in_service.version}`}>
        {m.limits_request?.own ? "New limits requested" : "Approve new limits"}
      </Link>
    );
  if (m.latest.id !== m.in_service?.id) {
    const { version, status } = m.latest;
    return (
      <Link to={`/models/${m.id}/versions/${version}`}>
        {m.approval === "requested" && !m.approval_request?.own
          ? `Approve v${version}`
          : `v${version}, ${m.approval_request ? "approval requested" : status.toLowerCase()}`}
      </Link>
    );
  }
  if ((m.open_reviews ?? 0) > 0) return <Link to="/reviews">Review requested</Link>;
  if (m.too_few_sensors)
    return <span title="A new version needs at least three sensors.">Fewer than 3 sensors</span>;
  return null;
}
