import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { fetchAudit, fetchModel, fetchScores, fetchStatusPeriods } from "../../api/models";
import type { AuditEntry, ModelDetail, VersionDetail } from "../../api/types";
import { formatDateTime, formatDuration, formatIso, formatLimit } from "../../app/format";
import { useCan } from "../../app/permissions";
import { useMe } from "../../app/session";
import { RANGE_PARAMS, useTimeRange } from "../../app/timeRange";
import { useTab } from "../../app/useTab";
import { TimeRangePicker } from "../../components/TimeRangePicker";
import { ReviewsPanel } from "./Reviews";
import { SaveAsTemplateButton } from "./SaveAsTemplate";
import { Chart, Legend } from "../../components/Chart";
import { trendPoints } from "../../components/chartData";
import { diZones } from "../../components/chartModel";
import { excludedPeriods, sensorLabel } from "../asset/assetModel";
import { isModelEngineer } from "../admin/adminModel";
import { FilterSelect } from "../../components/filters";
import { Empty, KeyValues, PageHeader, Panel, Pill, Tabs } from "../../components/ui";
import { ComparisonPanel } from "./Comparison";
import { ApprovalPanel } from "./Approval";
import { ChangeLimitsButton } from "./ChangeLimits";
import { LifecycleActions } from "./LifecycleActions";
import { canRescore } from "./modelsModel";
import { RescorePanel } from "./RescorePanel";
import { ShadowPanel } from "./Shadow";
import { startsLearnt } from "../check/startupModel";
import { validationReport } from "./builderModel";
import { ValidationReportTable } from "./ValidationReport";
import { ModeCoverage } from "../../components/ModeCoverage";
import { unread } from "../../components/unread";
import { algorithmName } from "./algorithmName";

/**
 * SCR-11 Model version detail (PDS §4.8, FR-MOD-06, FR-AUD-01): configuration, training
 * definition, validation metrics, playback of what this version scored, its alert limits,
 * and its audit history; model engineers can re-score a past period (FR-RUN-05).
 */
export function VersionPage() {
  const modelId = Number(useParams().modelId);
  const number = Number(useParams().version);
  const { range } = useTimeRange();
  const [tab, setTab] = useTab("tab", ["version", "comparison"], RANGE_PARAMS);
  const me = useMe();
  const can = useCan();
  const model = useQuery({
    queryKey: ["models", "detail", modelId],
    queryFn: ({ signal }) => fetchModel(modelId, signal),
  });
  const m = model.data;
  const version = m?.versions.find((v) => v.version === number);

  const playable =
    version && ["Deployed", "Paused", "Superseded", "Retired"].includes(version.status);
  const key = [range.from.toISOString(), range.to.toISOString()];
  const scores = useQuery({
    queryKey: ["scores", modelId, number, ...key],
    queryFn: ({ signal }) => fetchScores(modelId, range.from, range.to, 800, signal, number),
    enabled: !!playable,
  });
  const periods = useQuery({
    queryKey: ["models", "periods", modelId, number, ...key],
    queryFn: ({ signal }) => fetchStatusPeriods(modelId, range.from, range.to, number, signal),
    enabled: !!playable,
  });
  const audit = useQuery({
    queryKey: ["models", "audit", version?.id],
    queryFn: async ({ signal }) => {
      const [ofVersion, ofModel] = await Promise.all([
        fetchAudit("model_version", version!.id, signal),
        fetchAudit("model", modelId, signal),
      ]);
      return [...ofVersion.items, ...ofModel.items].sort((a, b) => b.ts.localeCompare(a.ts));
    },
    enabled: !!version && can("audit_log"),
    retry: false,
  });

  if (model.isError)
    return (
      <section className="pnl" role="alert">
        {model.error.message}
      </section>
    );
  if (!m) return unread([model], 8);
  if (!version) {
    return (
      <section className="pnl" role="alert">
        {m.asset_code} / {m.name} has no version {number}.{" "}
        <Link to="/models">Back to the models</Link>.
      </section>
    );
  }
  const di = m.alert_rules.find((r) => r.kind === "di");
  const report = validationReport(version.metrics);

  const inService = m.in_service?.id === version.id;
  return (
    <>
      <PageHeader
        parent={{ label: "Models", to: "/models" }}
        title={`${m.asset_code} / ${m.name} v${version.version}`}
        sub={
          <span className="chips">
            <Pill tone={inService ? "info" : "neutral"}>
              {inService ? "In service" : version.status}
            </Pill>
            <span>
              {algorithmName(version.algorithm)}, created{" "}
              {formatDateTime(new Date(version.created_at))}
            </span>
          </span>
        }
        actions={
          <>
            <VersionPicker model={m} current={number} />
            {isModelEngineer(me.data) && canRescore(version) && (
              <RescorePanel key={version.id} model={m} version={version} />
            )}
            {isModelEngineer(me.data) && <SaveAsTemplateButton versionId={version.id} />}
            {isModelEngineer(me.data) && (
              <Link className="btn btn-p" to={`/models/${m.id}/build/1`}>
                {["Draft", "Training", "Failed", "Validated"].includes(m.latest.status)
                  ? `Edit v${m.latest.version}`
                  : "New version"}
              </Link>
            )}
            <LifecycleActions model={m} buttons />
          </>
        }
      />
      <Tabs
        label="Model version"
        value={tab}
        onChange={setTab}
        tabs={[
          { value: "version", label: "Details" },
          { value: "comparison", label: "Algorithm comparison" },
        ]}
      />
      {tab === "comparison" ? (
        <ComparisonPanel key={m.id} modelId={m.id} algorithm={version.algorithm} />
      ) : (
        <>
          {version.error && (
            <p className="notice" role="alert">
              {version.error}
            </p>
          )}
          <ShadowPanel key={`shadow-${version.id}`} model={m} version={version} />
          <ApprovalPanel key={`approval-${version.id}`} model={m} version={version} />
          {playable && (
            <Panel title="Deviation Index as scored" actions={<TimeRangePicker />}>
              <Chart
                from={range.from.getTime()}
                to={range.to.getTime()}
                height={240}
                yMin={0}
                unit="%"
                toolbar
                label={`Deviation Index scored by v${version.version}`}
                hatched={excludedPeriods(periods.data ?? [], null, range.to.getTime()).map((p) => ({
                  ...p,
                  kind: p.reason.startsWith("Outside training envelope") ? "envelope" : "off",
                }))}
                zones={di && diZones(di.warning, di.alert)}
                series={
                  scores.data
                    ? [
                        {
                          points: trendPoints(scores.data, "di"),
                          cls: "pv",
                          name: "Deviation Index",
                          unit: "%",
                        },
                      ]
                    : []
                }
                limits={
                  di
                    ? [
                        { value: di.warning, cls: "lw" },
                        { value: di.alert, cls: "la" },
                      ]
                    : []
                }
              />
              <Legend
                items={[
                  { label: "Deviation" },
                  { cls: "w", label: "Warning" },
                  { cls: "a", label: "Alert" },
                  { cls: "st-envelope", label: "Outside training envelope" },
                  { cls: "st-off", label: "Not scored normally" },
                ]}
              />
            </Panel>
          )}
          <Panel title="Training">
            <KeyValues
              cols={2}
              rows={[
                [
                  version.training_periods && version.training_periods.length > 1
                    ? "Training periods"
                    : "Training period",
                  (version.training_periods ?? []).map(period).join("; ") || "—",
                ],
                [
                  "Validation period",
                  version.validation_period ? period(version.validation_period) : "—",
                ],
                ...(version.maintenance_periods?.length
                  ? [
                      [
                        "Left out for maintenance",
                        version.maintenance_periods.map(period).join("; "),
                      ] as [string, string],
                    ]
                  : []),
                ...(version.outage_periods?.length
                  ? [
                      ["Left out for outages", version.outage_periods.map(period).join("; ")] as [
                        string,
                        string,
                      ],
                    ]
                  : []),
                ["Operating mode", (version.mode_filters ?? []).join(" and ") || "Always"],
                ["Parameters", parametersText(version.params) || "—"],
                ...cyclesKept(version),
              ]}
            />
          </Panel>
          {report ? (
            <Panel title="Validation report">
              <ValidationReportTable
                report={report}
                limitsSet={!["Draft", "Training", "Validated", "Failed"].includes(version.status)}
              />
            </Panel>
          ) : version.metrics ? (
            <Panel title="Validation report">
              <Empty>No report was kept for this version.</Empty>
            </Panel>
          ) : null}
          <SensorsAndLimits
            model={m}
            version={version}
            actions={
              inService &&
              isModelEngineer(me.data) && <ChangeLimitsButton model={m} version={version} />
            }
          />
          <ModeCoverage asset={m.asset_code} tagIds={version.sensors.map((s) => s.tag_id)} />
          <ReviewsPanel modelId={m.id} />
          {can("audit_log") && (
            <Panel title="History">
              {audit.data ? <AuditTable entries={audit.data} /> : unread([audit], 4)}
            </Panel>
          )}
        </>
      )}
    </>
  );
}

const STATE_TEXT: Record<string, string> = {
  "Active-Unacknowledged": "Active, not acknowledged",
  "Active-Acknowledged": "Active, acknowledged",
  "RTN-Unacknowledged": "Returned, not acknowledged",
};

function period(p: { start: string; end: string }): string {
  return `${formatDateTime(new Date(p.start))} to ${formatDateTime(new Date(p.end))}`;
}

/** The other versions of the model; nothing while there is only one. */
const PARAMETERS: Record<string, string> = {
  cycle_s: "Scoring cycle",
  settle_s: "Settling time",
  duty_sensors: "Duty sensors",
};

/** The training parameters in words. The random seed is in the audit record only. */
function parametersText(params: VersionDetail["params"]): string {
  return Object.entries(params)
    .filter(([k, v]) => k !== "seed" && v !== 0 && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => {
      const shown = Array.isArray(v)
        ? v.join(", ")
        : k.endsWith("_s") && typeof v === "number"
          ? formatDuration(v * 1000)
          : String(v);
      return `${PARAMETERS[k] ?? k} ${shown}`;
    })
    .join("; ");
}

function VersionPicker({ model, current }: { model: ModelDetail; current: number }) {
  const navigate = useNavigate();
  if (model.versions.length < 2) return null;
  return (
    <FilterSelect
      label="Version"
      all={null}
      value={String(current)}
      options={[...model.versions]
        .reverse()
        .map((v) => ({ value: String(v.version), label: `v${v.version}, ${v.status}` }))}
      onChange={(v) => void navigate(`/models/${model.id}/versions/${v}`, { replace: true })}
    />
  );
}

function cyclesKept(version: VersionDetail): [string, string][] {
  const metrics = version.metrics;
  if (!metrics) return [];
  const value = (key: string) =>
    typeof metrics[key] === "number" ? metrics[key].toLocaleString("en-GB") : "—";
  const floored = Array.isArray(metrics.floored_sensors)
    ? (metrics.floored_sensors as string[])
    : [];
  const starts = startsLearnt(metrics);
  return [
    ["Training cycles kept", `${value("training_retained")} of ${value("training_cycles")}`],
    ["Validation cycles kept", `${value("validation_retained")} of ${value("validation_cycles")}`],
    ...(floored.length
      ? ([["Sensors at their scale floor", floored.join(", ")]] as [string, string][])
      : []),
    ...(starts
      ? ([
          [
            "Start-up range",
            starts.starts >= starts.needed
              ? `From ${starts.starts} starts`
              : `None, ${starts.starts} of the ${starts.needed} starts it needs`,
          ],
        ] as [string, string][])
      : []),
  ];
}

/** One row per sensor with the limits in force on it, below the rule on the Deviation Index. */
function SensorsAndLimits({
  model,
  version,
  actions,
}: {
  model: ModelDetail;
  version: VersionDetail;
  actions: ReactNode;
}) {
  const di = model.alert_rules.find((r) => r.kind === "di");
  const ruleOf = new Map(
    model.alert_rules.filter((r) => r.kind !== "di").map((r) => [r.tag_id, r]),
  );
  const cells = (r: ModelDetail["alert_rules"][number] | undefined) =>
    r ? (
      <>
        <td className="num">{formatLimit(r.warning)}</td>
        <td className="num">{formatLimit(r.alert)}</td>
        <td className="num">
          {r.persistence_n !== undefined ? `${r.persistence_n} of ${r.persistence_m}` : "—"}
        </td>
        <td>{STATE_TEXT[r.state] ?? r.state}</td>
      </>
    ) : (
      <td colSpan={4} className="sec">
        —
      </td>
    );
  return (
    <Panel title={`Sensors and alert limits (${version.sensors.length})`} actions={actions}>
      <div className="tw">
        <table className="tb">
          <thead>
            <tr>
              <th scope="col">Rule on</th>
              <th scope="col">Measure</th>
              <th scope="col">Required</th>
              <th scope="col" className="num">
                Warning
              </th>
              <th scope="col" className="num">
                Alert
              </th>
              <th scope="col" className="num">
                Cycles
              </th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            {di && (
              <tr>
                <td>
                  <b>Deviation Index</b>
                </td>
                <td>DI, %</td>
                <td />
                {cells(di)}
              </tr>
            )}
            {version.sensors.map((s) => (
              <tr key={s.tag_id}>
                <td>{sensorLabel(s)}</td>
                <td>{ruleOf.has(s.tag_id) ? "|z|" : ""}</td>
                <td>{s.required ? "Yes" : ""}</td>
                {cells(ruleOf.get(s.tag_id))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

const AUDIT_ACTIONS: Record<string, string> = {
  create: "Model created",
  update_draft: "Draft changed",
  fix_failed: "Failed version reopened",
  new_version: "New version",
  train: "Training started",
  trained: "Trained and validated",
  train_failed: "Training failed",
};

function AuditTable({ entries }: { entries: AuditEntry[] }) {
  if (!entries.length) return <Empty>No changes recorded.</Empty>;
  return (
    <div className="tw">
      <table className="tb">
        <thead>
          <tr>
            <th scope="col">Time</th>
            <th scope="col">Change</th>
            <th scope="col">Status after</th>
            <th scope="col">By</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((e) => (
            <tr key={e.id}>
              <td>
                <time dateTime={e.ts} title={formatIso(new Date(e.ts))}>
                  {formatDateTime(new Date(e.ts))}
                </time>
              </td>
              <td>{AUDIT_ACTIONS[e.action] ?? sentence(e.action)}</td>
              <td>{e.after && "status" in e.after ? String(e.after.status) : "—"}</td>
              <td>{e.actor_type === "system" ? "System" : `User ${e.user_id ?? "?"}`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function sentence(code: string): string {
  const text = code.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
