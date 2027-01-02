import { settlingOf, worstModel } from "../asset/assetModel";
import { keepPreviousData, useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { fetchDiagnosis } from "../../api/diagnostics";
import { fetchModel, fetchScores } from "../../api/models";
import { fetchAllAlerts } from "../../api/alerts";
import type { AssetNode, ModelDetail } from "../../api/types";
import { chartEvents } from "../../app/chartEvents";
import { useMaintenance } from "../../app/maintenance";
import { useCasesOf, useOpenAlerts, WINDOWS, windowMs, type WindowKey } from "../../app/data";
import { formatDateTime, nameBeside } from "../../app/format";
import { ReadError, Reads } from "../../components/Reads";
import { known } from "../../components/readState";
import { ScoringStale } from "../../components/ScoringStale";
import { useScope } from "../../app/scope";
import { alertState, alertText, causeName, plainReason } from "../../app/words";
import { Chart, Legend } from "../../components/Chart";
import { ChartGroup, EventLegend } from "../../components/ChartGroup";
import { trendPoints } from "../../components/chartData";
import {
  type ChartEvent,
  diZones,
  useChartGroup,
  useSettledWindow,
} from "../../components/chartModel";
import {
  Badge,
  BandPill,
  Empty,
  HealthBar,
  HowTo,
  RecordLink,
  Kpis,
  PageHeader,
  Panel,
  Pill,
  Seg,
} from "../../components/ui";
import { BANDS } from "../../components/status";

export function OverviewPage() {
  const scope = useScope();
  const [params, setParams] = useSearchParams();
  const win = (params.get("window") as WindowKey | null) ?? "7d";
  const alerts = useOpenAlerts();

  const monitored = scope.equipment.filter((n) => n.band !== null);
  const ids = new Set(scope.equipment.map((n) => n.id));
  const byBand = (b: string) => monitored.filter((n) => n.band === b).length;
  // Warnings are on the watch list; the band Watch shows them here.
  const scopedAlerts = (alerts.data ?? []).filter(
    (a) => ids.has(a.asset_id) && a.severity === "Alert",
  );
  const unack = scopedAlerts.filter(
    (a) => a.state === "Active-Unacknowledged" || a.state === "RTN-Unacknowledged",
  ).length;

  // The most urgent open alert of each equipment ranks it within its band.
  const priority = new Map<number, string>();
  (alerts.data ?? []).forEach((a) => {
    const p = a.priority ?? "P9";
    if (a.severity !== "Warning" && p < (priority.get(a.asset_id) ?? "P9"))
      priority.set(a.asset_id, p);
  });
  // One poor cycle makes a machine Unknown; with an open alert it keeps its place.
  const rank = (n: AssetNode) =>
    BANDS.indexOf(n.band === "Unknown" && priority.has(n.id) ? "Alert" : n.band!);
  const attention = monitored
    .filter((n) => (n.band === "Not running" ? priority.has(n.id) : n.band !== "Healthy"))
    .sort(
      (a, b) =>
        rank(a) - rank(b) ||
        (priority.get(a.id) ?? "P9").localeCompare(priority.get(b.id) ?? "P9") ||
        (a.health ?? 101) - (b.health ?? 101),
    );
  const [picked, setPicked] = useState<number | null>(null);
  const current: AssetNode | undefined =
    attention.find((n) => n.id === picked) ?? attention[0] ?? monitored[0];

  // Without a health the band comes from a fixed limit: the model has nothing to say on it.
  const diagnosed = (n: AssetNode) =>
    (n.band === "Alert" || n.band === "Watch") && (worstModel(n.models)?.health ?? null) !== null;
  const causes = useQueries({
    queries: attention.slice(0, 8).map((n) => ({
      queryKey: ["models", worstModel(n.models)?.model_id, "diagnosis", "now"],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        fetchDiagnosis(worstModel(n.models)!.model_id, null, signal),
      enabled: diagnosed(n),
      staleTime: 60_000,
    })),
  });

  // Colour only where something needs attention (ISA-101).
  const tone = <T extends string>(n: number, t: T) => (n > 0 ? t : undefined);
  const kpis = [
    {
      label: "Monitored",
      value: monitored.length,
      to: "/equipment",
    },
    {
      label: "In alert",
      value: byBand("Alert"),
      tone: tone(byBand("Alert"), "danger"),
      to: "/equipment?band=Alert",
    },
    {
      label: "In watch",
      value: byBand("Watch"),
      tone: tone(byBand("Watch"), "warning"),
      to: "/equipment?band=Watch",
    },
    {
      label: "Unknown",
      value: byBand("Unknown"),
      tone: tone(byBand("Unknown"), "unknown"),
      to: "/equipment?band=Unknown",
    },
    {
      label: "Unacknowledged",
      value: unack,
      tone: tone(unack, "warning"),
      to: "/alerts?q=unack",
    },
  ];

  const events = [...scopedAlerts]
    .sort((a, b) => b.raised_at.localeCompare(a.raised_at))
    .slice(0, 5);

  return (
    <>
      <PageHeader
        title="Overview"
        actions={
          <>
            <HowTo title="How to read this view">
              Ranked by band, then health: 100 is normal, 50 is at an alert limit. Unknown means
              that the model cannot score, not that the equipment is healthy.
            </HowTo>
            <Seg
              label="Time window"
              value={win}
              options={WINDOWS}
              onChange={(v) => {
                params.set("window", v);
                setParams(params, { replace: true });
              }}
            />
          </>
        }
      />
      <ScoringStale />
      <Reads of={[scope.read, alerts]}>
        <Kpis label="Fleet summary" items={kpis} />
        <Panel
          title="Equipment needing attention"
          id="att-h"
          actions={
            <Link className="btn btn-g btn-sm" to="/equipment">
              View all
            </Link>
          }
        >
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Band</th>
                  <th>Equipment</th>
                  <th>Likely cause</th>
                  <th>Health</th>
                </tr>
              </thead>
              <tbody>
                {attention.slice(0, 8).map((n, i) => {
                  const diag = causes[i]?.data;
                  const cause =
                    n.band === "Unknown"
                      ? settlingOf(n)
                        ? "After a start"
                        : plainReason(worstModel(n.models)?.reason)
                      : n.band === "Not running"
                        ? "Stopped with an open alert"
                        : !diagnosed(n)
                          ? "Cannot be assessed"
                          : diag?.cause
                            ? `${causeName(diag.cause)}${diag.cause.confirmed ? "" : ", not confirmed"}`
                            : known(causes[i]!, "No clear match");
                  return (
                    <tr
                      key={n.id}
                      className={`click${current?.id === n.id ? " sel" : ""}`}
                      tabIndex={0}
                      onClick={() => setPicked(n.id)}
                      onKeyDown={(e) => e.key === "Enter" && setPicked(n.id)}
                    >
                      <td>
                        <BandPill band={n.band} settlingUntil={settlingOf(n)} />
                      </td>
                      <td className="nm">
                        <RecordLink to={`/assets/${n.id}`}>{n.code}</RecordLink>{" "}
                        <span className="sec s13">{nameBeside(n.code, n.name)}</span>
                      </td>
                      <td className="w">{cause}</td>
                      <td>
                        <HealthBar health={n.health} band={n.band} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {attention.length === 0 && <Empty>Nothing needs attention in this scope.</Empty>}
          </div>
        </Panel>
        {current ? (
          <TrendPanel node={current} windowMs={windowMs(win)} />
        ) : (
          <Panel title="Deviation trend">
            <Empty>No equipment is monitored in this scope.</Empty>
          </Panel>
        )}
        <Panel
          title="Latest alerts"
          id="ev-h"
          actions={
            <Link className="btn btn-g btn-sm" to="/alerts">
              All alerts
            </Link>
          }
        >
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Opened</th>
                  <th>Equipment</th>
                  <th>Alert</th>
                  <th>Priority</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {events.map((e) => {
                  const st = alertState(e.state);
                  return (
                    <tr key={e.id}>
                      <td className="sec">{formatDateTime(new Date(e.raised_at))}</td>
                      <td>
                        <RecordLink to={`/assets/${e.asset_id}`}>{e.asset_code}</RecordLink>
                      </td>
                      <td>{alertText(e)}</td>
                      <td>
                        <Badge>{e.priority ?? "—"}</Badge>
                      </td>
                      <td className="nm">
                        <Pill tone={st.tone}>{st.label}</Pill>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {events.length === 0 && <Empty>No open alerts in this scope.</Empty>}
          </div>
        </Panel>
      </Reads>
    </>
  );
}

function TrendPanel({ node, windowMs: span }: { node: AssetNode; windowMs: number }) {
  const modelId = worstModel(node.models)?.model_id;
  const [to] = useState(() => Date.now());
  const from = to - span;
  const model = useQuery({
    queryKey: ["models", modelId],
    queryFn: ({ signal }) => fetchModel(modelId!, signal),
    enabled: !!modelId,
  });
  const history = useQuery({
    queryKey: ["alerts", "asset", node.code, "history"],
    queryFn: async ({ signal }) =>
      (await fetchAllAlerts({ asset: node.code, includeClosed: true }, signal, 2000)).items,
  });
  const cases = useCasesOf(node);
  const maintenance = useMaintenance(node.id);
  const events = chartEvents({
    alerts: history.data,
    cases: cases.data ?? [],
    maintenance: maintenance.data,
    model: model.data,
    now: to,
  });
  return (
    <Panel
      title={`Deviation of ${node.name}${node.name.includes(node.code) ? "" : ` ${node.code}`}`}
      id="tr-h"
      actions={
        <Link className="btn btn-p btn-sm" to={`/assets/${node.id}`}>
          Review
        </Link>
      }
    >
      {modelId && model.data ? (
        <ChartGroup from={from} to={to}>
          <TrendChartBody model={model.data} code={node.code} events={events} />
        </ChartGroup>
      ) : modelId ? (
        <Reads of={[model]}>{null}</Reads>
      ) : (
        <Empty>No model scores this equipment yet.</Empty>
      )}
    </Panel>
  );
}

function TrendChartBody({
  model,
  code,
  events,
}: {
  model: ModelDetail;
  code: string;
  events: ChartEvent[];
}) {
  const group = useChartGroup()!;
  const shown = useSettledWindow(group.window);
  const scores = useQuery({
    queryKey: ["scores", model.id, "window", shown.from, shown.to],
    queryFn: ({ signal }) =>
      fetchScores(model.id, new Date(shown.from), new Date(shown.to), 400, signal),
    placeholderData: keepPreviousData,
  });
  const rule = model.alert_rules.find((r) => r.kind === "di");
  return (
    <>
      <ReadError reads={[scores]} />
      <Chart
        from={group.extent.from}
        to={group.extent.to}
        height={280}
        yMin={0}
        yTitle="Deviation, %"
        unit="%"
        toolbar
        label={`Deviation trend for ${code}`}
        events={events}
        zones={rule ? diZones(rule.warning, rule.alert) : undefined}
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
          rule
            ? [
                { value: rule.warning, cls: "lw" },
                { value: rule.alert, cls: "la" },
              ]
            : []
        }
      />
      <Legend
        items={[
          { label: "Deviation %" },
          { cls: "w", label: "Warning" },
          { cls: "a", label: "Alert" },
        ]}
      />
      <EventLegend events={events} />
    </>
  );
}
