import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { fetchModels } from "../../api/models";
import { useBreadcrumbs } from "../../app/breadcrumbs";
import { formatDateTime, formatDi, formatIso } from "../../app/format";
import { Pill } from "../../components/ui";
import { StatusChip } from "../../components/StatusChip";
import { Skeleton } from "../fleet/FleetPage";
import { LifecycleActions } from "./LifecycleActions";
import { alertRate } from "./modelsModel";
import { useRowKeys } from "../../components/tableKeys";
import { ApplyTemplate } from "./ApplyTemplate";
import { algorithmName } from "./algorithmName";

/**
 * SCR-10 Model management (PDS §4.8, FR-MOD-07): every model with the version in service,
 * its runtime status, when it was trained, its alert rate, and the lifecycle actions.
 */
export function ModelsPage() {
  const rowKeys = useRowKeys();
  useBreadcrumbs([{ label: "Model management" }]);
  const [params, setParams] = useSearchParams();
  const status = params.get("status");
  const applying = params.get("apply") === "template";
  const models = useQuery({
    queryKey: ["models", "list"],
    queryFn: ({ signal }) => fetchModels(signal),
  });
  const rows = useMemo(
    () =>
      (models.data ?? [])
        .filter((m) => !status || (m.runtime?.status ?? "Not scored yet") === status)
        .sort((a, b) => a.asset_code.localeCompare(b.asset_code) || a.name.localeCompare(b.name)),
    [models.data, status],
  );
  const statuses = [
    ...new Set((models.data ?? []).map((m) => m.runtime?.status ?? "Not scored yet")),
  ].sort();

  return (
    <>
      {applying && (
        <ApplyTemplate
          onClose={() =>
            setParams((c) => {
              const p = new URLSearchParams(c);
              p.delete("apply");
              return p;
            })
          }
        />
      )}
      <section className="pnl" aria-labelledby="models-title">
        <div className="pnlh">
          <h2 id="models-title" className="pt">
            Models ({rows.length})
          </h2>
          <label className="fld fld-inline">
            <span>Runtime status</span>
            <select
              className="in"
              value={status ?? ""}
              onChange={(e) =>
                setParams((c) => {
                  const p = new URLSearchParams(c);
                  if (e.target.value) p.set("status", e.target.value);
                  else p.delete("status");
                  return p;
                })
              }
            >
              <option value="">All</option>
              {statuses.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        </div>
        {models.isPending ? (
          <Skeleton rows={6} />
        ) : models.isError ? (
          <p role="alert">{models.error.message}</p>
        ) : rows.length === 0 ? (
          <p className="sec">
            No models{status ? ` with status ${status}` : ""}. Use New model to build one.
          </p>
        ) : (
          <div className="tw">
            <table ref={rowKeys} className="tb">
              <thead>
                <tr>
                  <th scope="col">Asset / model</th>
                  <th scope="col">In service</th>
                  <th scope="col">Runtime</th>
                  <th scope="col">Band</th>
                  <th scope="col" className="num">
                    DI
                  </th>
                  <th scope="col">Trained / deployed</th>
                  <th scope="col" className="num">
                    Alerts (30 d)
                  </th>
                  <th scope="col">Latest version</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((m) => {
                  const current = m.in_service;
                  const when = current?.status_changed_at ?? current?.created_at;
                  const newer = m.latest.id !== current?.id;
                  return (
                    <tr key={m.id}>
                      <td>
                        <Link
                          className="mono"
                          to={`/models/${m.id}/versions/${current?.version ?? m.latest.version}`}
                        >
                          {m.asset_code} / {m.name}
                        </Link>
                        {(m.open_reviews ?? 0) > 0 && (
                          <div style={{ marginTop: 4 }}>
                            <span className="pill p-warning">
                              <span className="d" />
                              Review requested
                            </span>
                          </div>
                        )}
                        {m.too_few_sensors && (
                          <div
                            style={{ marginTop: 4 }}
                            title="Made before the minimum of three sensors. It keeps running; a new version needs at least three."
                          >
                            <span className="pill p-warning">
                              <span className="d" />
                              Fewer than 3 sensors
                            </span>
                          </div>
                        )}
                      </td>
                      <td>
                        {current ? (
                          `v${current.version} · ${algorithmName(current.algorithm)}${current.status === "Deployed" ? "" : ` · ${current.status}`}`
                        ) : (
                          <span className="sec">none</span>
                        )}
                      </td>
                      <td>
                        <Pill tone={m.runtime?.status === "Running" ? "info" : "unknown"}>
                          {m.runtime?.status ?? "Not scored yet"}
                        </Pill>
                      </td>
                      <td>
                        {m.runtime ? (
                          <StatusChip kind="band" value={m.runtime.band} size="s" />
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="num">{formatDi(m.runtime?.di)}</td>
                      <td>
                        {when ? (
                          <time dateTime={when} title={formatIso(new Date(when))}>
                            {formatDateTime(new Date(when))}
                          </time>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="num" title={`${m.alerts_30d} raised in the last 30 days`}>
                        {alertRate(m.alerts_30d)}
                      </td>
                      <td>
                        {newer ? (
                          <Link to={`/models/${m.id}/versions/${m.latest.version}`}>
                            v{m.latest.version} · {m.latest.status}
                          </Link>
                        ) : (
                          <span className="sec">—</span>
                        )}
                        {m.approval === "requested" && (
                          <div style={{ marginTop: 4 }}>
                            <span className="pill p-warning">
                              <span className="d" />
                              Awaiting approval
                            </span>
                          </div>
                        )}
                      </td>
                      <td>
                        <LifecycleActions model={m} compact />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
