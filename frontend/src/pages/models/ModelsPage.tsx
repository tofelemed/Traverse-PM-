import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";

import type { ModelSummary } from "../../api/types";
import { useModels, useStopped } from "../../app/data";
import { formatDate, formatDi, formatIso } from "../../app/format";
import { settlingText } from "../../app/words";
import { ScoringStale } from "../../components/ScoringStale";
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
  const stopped = useStopped();
  const runtimeOf = (m: ModelSummary) =>
    stopped(m) ? "Stopped" : (m.runtime?.status ?? "Not scored yet");
  const all = useMemo(() => models.data ?? [], [models.data]);
  const versionOf = (m: ModelSummary) => m.in_service ?? m.latest;
  const rows = all
    .filter(
      (m) =>
        (!status || runtimeOf(m) === status) &&
        (!algorithm || versionOf(m).algorithm === algorithm) &&
        `${m.asset_code} / ${m.name}`.toLowerCase().includes(q.trim().toLowerCase()),
    )
    .sort((a, b) => a.asset_code.localeCompare(b.asset_code) || a.name.localeCompare(b.name));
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
      <ScoringStale />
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
                  <th scope="col" className="only-wide">
                    Algorithm
                  </th>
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
                  <Row key={m.id} m={m} runtime={runtimeOf(m)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}

function Row({ m, runtime }: { m: ModelSummary; runtime: string }) {
  const current = m.in_service;
  const since = current?.status_changed_at ?? current?.created_at;
  return (
    <tr>
      <td className="nm">
        <RecordLink to={`/models/${m.id}/versions/${current?.version ?? m.latest.version}`}>
          {m.asset_code} / {m.name}
        </RecordLink>
      </td>
      <td className="nm">
        {current ? (
          <>
            v{current.version}
            {current.status !== "Deployed" && `, ${current.status.toLowerCase()}`}{" "}
            {since && (
              <time className="sec only-wide" dateTime={since} title={formatIso(new Date(since))}>
                since {formatDate(new Date(since))}
              </time>
            )}
          </>
        ) : (
          <span className="sec">None</span>
        )}
      </td>
      <td className="only-wide">{algorithmName((current ?? m.latest).algorithm)}</td>
      <td className="nm">
        <Pill tone={runtime === "Running" ? "info" : "unknown"}>
          {m.runtime?.settling_until && runtime !== "Stopped"
            ? settlingText(m.runtime.settling_until)
            : runtime}
        </Pill>
      </td>
      <td>{m.runtime ? <StatusChip kind="band" value={m.runtime.band} size="s" /> : "—"}</td>
      <td className="num">{formatDi(m.runtime?.di)}</td>
      <td className="num" title={`${m.alerts_30d} raised in the last 30 days`}>
        {alertRate(m.alerts_30d)}
      </td>
      <td className="nm">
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
