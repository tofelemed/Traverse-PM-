import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";

import { endExclusion } from "../../api/admin";
import { fetchAllAlerts } from "../../api/alerts";
import { fetchAsset } from "../../api/assets";
import { errorMessages } from "../../api/client";
import { fetchDiagnosis } from "../../api/diagnostics";
import {
  type Forecast,
  type ForecastIn,
  type Reference,
  fetchForecast,
  fetchForecasts,
  runForecast,
} from "../../api/forecasts";
import {
  fetchLatest,
  fetchModel,
  fetchModels,
  fetchOutputs,
  fetchScores,
  fetchStatusPeriods,
} from "../../api/models";
import type {
  Alert,
  ModelDetail,
  SensorNow,
  SensorTrend,
  StatusPeriod,
  ZonedTag,
} from "../../api/types";
import { chartEvents } from "../../app/chartEvents";
import { useMaintenance } from "../../app/maintenance";
import { taskText } from "../../app/work";
import { caseIsOpen, useCasesOf, useRoleName, useSensorHealth } from "../../app/data";
import { formatDateTime, formatEntered } from "../../app/format";
import { NUMBER_HINT, readNumber } from "../../app/numbers";
import { outageLine, useOutagesOver } from "../../app/outages";
import { useCan } from "../../app/permissions";
import { find, nodesAbove, placeText, useScope } from "../../app/scope";
import { PRESET_LABELS, useTimeRange } from "../../app/timeRange";
import { NE107_CODE, plainDescription, shortTag } from "../../app/words";
import { ScoringStale } from "../../components/ScoringStale";
import { Criticality } from "../../components/Criticality";
import { Chart, Legend, type Pt } from "../../components/Chart";
import {
  ChartControls,
  ChartGroup,
  ChartOverview,
  EventLegend,
  EventList,
} from "../../components/ChartGroup";
import { TimeRangePicker } from "../../components/TimeRangePicker";
import { trendPoints } from "../../components/chartData";
import {
  type ChartEvent,
  diZones,
  hasZones,
  healthZones,
  useChartGroup,
  useSettledWindow,
  zoneLimits,
  zoneRanges,
} from "../../components/chartModel";
import {
  Badge,
  Empty,
  HowTo,
  PageHeader,
  Panel,
  Pill,
  Problems,
  Seg,
  Tabs,
} from "../../components/ui";
import { AckDialog, CaseDialog } from "../alerts/AlertDialogs";
import { byUrgency, needsAck, soonestLimit } from "../alerts/alertsModel";
import {
  WINDOW_CHOICES,
  crossingText,
  defaultTarget,
  forecastAlertId,
  forecastChart,
  limitName,
  methodText,
  openingForecast,
  statedForecast,
} from "../diagnostics/forecastModel";
import { AssetMenu } from "../asset/AssetMenu";
import { worstModel } from "../asset/assetModel";
import { CompareTab } from "./CompareTab";
import { Conclusion } from "./Conclusion";
import { ControlLoopTab } from "./ControlLoopTab";
import { ExcludeDialog } from "./ExcludeDialog";
import { MaintenanceTab } from "./MaintenanceTab";
import { StartupTab } from "./StartupTab";
import { ReadError } from "../../components/Reads";
import { failedReads } from "../../components/readState";
import { SimilarCases } from "../../components/SimilarCases";
import { unread } from "../../components/unread";
import { sameType } from "./compareModel";
import { findings, useAssetLoops } from "./loopModel";
import { hasStartupRange } from "./startupModel";

type Tab =
  "trends" | "diagnosis" | "forecast" | "sensors" | "startup" | "loop" | "maintenance" | "compare";

export function AnalysisPage() {
  const { assetId } = useParams();
  const id = Number(assetId);
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab | null) ?? "trends";
  const { range } = useTimeRange();
  const from = range.from.getTime();
  const now = range.to.getTime();
  const period = range.preset
    ? PRESET_LABELS[range.preset].toLowerCase()
    : `${formatDateTime(range.from)} to ${formatDateTime(range.to)}`;
  const asset = useQuery({
    queryKey: ["assets", id],
    queryFn: ({ signal }) => fetchAsset(id, signal),
  });
  const alerts = useQuery({
    queryKey: ["alerts", "asset", asset.data?.code],
    queryFn: async ({ signal }) =>
      (await fetchAllAlerts({ asset: asset.data!.code }, signal)).items,
    enabled: !!asset.data,
  });
  const open = (alerts.data ?? []).filter((x) => !x.closed_at);
  // A link from the alert list or an e-mail names its alert; the page is then about that one.
  const askedAlert = open.find((x) => x.id === Number(params.get("alert")));
  // Several models may score one equipment: the one chosen, the alert's, or the worst.
  const models = asset.data?.health.models ?? [];
  const asked = Number(params.get("model")) || askedAlert?.model_id;
  const chosen = models.find((x) => x.model_id === asked) ?? worstModel(models);
  const modelId = chosen?.model_id;
  const model = useQuery({
    queryKey: ["models", modelId],
    queryFn: ({ signal }) => fetchModel(modelId!, signal),
    enabled: !!modelId,
  });
  const latest = useQuery({
    queryKey: ["models", modelId, "latest"],
    queryFn: ({ signal }) => fetchLatest(modelId!, null, signal),
    enabled: !!model.data?.in_service,
  });
  const ownModels = useQuery({
    queryKey: ["models", "of", asset.data?.code],
    queryFn: ({ signal }) => fetchModels(signal, asset.data!.code),
    enabled: !!asset.data && !modelId, // none in service: is one being made?
  });
  const inPreparation = ownModels.data?.find((x) => x.latest.status !== "Retired");
  const history = useQuery({
    queryKey: ["alerts", "asset", asset.data?.code, "history"],
    queryFn: async ({ signal }) =>
      (await fetchAllAlerts({ asset: asset.data!.code, includeClosed: true }, signal, 2000)).items,
    enabled: !!asset.data,
  });
  const { tree } = useScope();
  const cases = useCasesOf(asset.data);
  const may = useCan();
  const forecasts = useQuery({
    queryKey: ["forecasts", modelId],
    queryFn: ({ signal }) => fetchForecasts(modelId!, 20, signal),
    enabled: !!modelId,
  });
  // What is wrong now comes before what is over but not acknowledged: the button counts those.
  const ofModel = open
    .filter((x) => x.model_id === modelId)
    .sort((x, y) => Number(y.condition_active) - Number(x.condition_active) || byUrgency(x, y));
  const named = ofModel.find((x) => x.id === askedAlert?.id);
  const shownAlert = named ?? ofModel[0];
  // The time left is the equipment's: a newer alert without a forecast does not hide the limit
  // that another one is heading for.
  const limitAlert =
    shownAlert && soonestLimit([shownAlert, ...ofModel.filter((x) => x.condition_active)]);
  const listed = statedForecast(forecasts.data ?? [], limitAlert);
  // Trials, run again each cycle while somebody looks at them, can push it out of the list.
  const further = useQuery({
    queryKey: ["forecasts", "one", limitAlert?.forecast_id],
    queryFn: ({ signal }) => fetchForecast(limitAlert!.forecast_id!, signal),
    enabled: !!limitAlert?.forecast_id && forecasts.isSuccess && !listed,
  });
  const forecast = listed ?? (limitAlert?.forecast_id ? further.data : undefined);
  const tabAlert = named ?? limitAlert; // whose forecast the Time to limit tab opens
  const loops = useAssetLoops(id, from);
  const maintenance = useMaintenance(id);
  const outages = useOutagesOver(id);
  const [dialog, setDialog] = useState<"ack" | "case" | null>(null);

  const a = asset.data;
  const level = find(tree, id)?.level;
  if (level && level !== "equipment") return <Navigate to={`/units/${id}`} replace />;
  if (!a) return unread([asset]);
  const told = [alerts, cases, forecasts, further]; // what the conclusion is drawn from

  const m = model.data;
  const outage = outageLine(outages.data ?? []);
  const loadingModel = !!modelId && model.isPending;
  const unack = open.filter(needsAck);
  // a link may name an alert that has closed since
  const closedAlert =
    alerts.isSuccess && !askedAlert
      ? history.data?.find((x) => x.id === Number(params.get("alert")) && x.closed_at)
      : undefined;
  // An alert that is in no case is not in hand because another alert is.
  const openCases = (cases.data ?? []).filter(caseIsOpen);
  const openCase = shownAlert ? openCases.find((c) => c.id === shownAlert.case_id) : openCases[0];
  const otherCase = openCase ? undefined : openCases[0];
  const sensors = latest.data?.sensors ?? [];
  const health = chosen ? chosen.health : a.health.health;
  const band = chosen ? chosen.band : a.health.band;
  const setTab = (t: Tab) => {
    params.set("tab", t);
    setParams(params, { replace: true });
  };
  const alike = sameType(tree, id);
  const loopFindings = findings(loops.data?.loops ?? [], loops.data?.instruments ?? []);
  const unit = nodesAbove(tree, id)
    .reverse()
    .find((n) => n.level === "unit");
  const events = chartEvents({
    alerts: history.data,
    cases: cases.data ?? [],
    maintenance: maintenance.data,
    model: m,
    now,
  });
  const caseCandidates = open.filter((x) => !x.case_id && !x.closed_at);

  return (
    <>
      <PageHeader
        parent={
          unit
            ? { label: unit.name, to: `/units/${unit.id}` }
            : { label: "Equipment", to: "/equipment" }
        }
        title={`${a.name}${a.name.includes(a.code) ? "" : ` ${a.code}`}`}
        sub={
          <>
            {[placeText(tree, id), a.health.asset_type_name ?? a.asset_type, "Criticality"]
              .filter(Boolean)
              .join(". ")}{" "}
            {a.criticality ? <Criticality of={a} /> : "not classified"}
            {outage && `. ${outage.text}`}
          </>
        }
        actions={
          <>
            <HowTo title="How to read this page">
              The Deviation Index measures how far the sensors are from what the model predicts.
              Health is 100 at normal and 50 at the alert limit. Hatched periods were not scored
              normally.
            </HowTo>
            {may("alert_actions") && unack.length > 0 && (
              <button className="btn btn-s" type="button" onClick={() => setDialog("ack")}>
                Acknowledge ({unack.length})
              </button>
            )}
            {openCase ? (
              <Link className="btn btn-p" to={`/cases/${openCase.id}`}>
                Open {openCase.number}
              </Link>
            ) : (
              may("manage_cases") &&
              caseCandidates.length > 0 && (
                <button className="btn btn-p" type="button" onClick={() => setDialog("case")}>
                  Create case
                </button>
              )
            )}
            <AssetMenu place={a} modelId={m?.id} />
          </>
        }
      />
      <ScoringStale />
      <ReadError reads={[outages]} />
      <ChartGroup from={from} to={now}>
        {failedReads(told).length ? (
          <ReadError reads={told} />
        ) : (
          <Conclusion
            model={m}
            inPreparation={inPreparation}
            loading={loadingModel || ownModels.isLoading || told.some((r) => r.isLoading)}
            health={health}
            band={band}
            alert={shownAlert}
            others={open.length - (shownAlert ? 1 : 0)}
            alertsUrl={`/alerts?scope=${encodeURIComponent(a.code)}`}
            closedAlert={closedAlert}
            // still running when it was last scored: the outage has only just begun
            stoppedAt={m?.runtime?.status === "Running" ? null : m?.runtime?.since}
            openCase={openCase}
            otherCase={otherCase}
            forecast={forecast}
            limitAlert={limitAlert?.id === shownAlert?.id ? undefined : limitAlert}
            limitCase={openCases.find((c) => c.id === limitAlert?.case_id)}
            forecastUnit={sensors.find((s) => s.tag_id === forecast?.tag_id)?.unit}
            vibration={[...sensors, ...(latest.data?.zoned ?? [])]}
            picker={
              models.length > 1 && (
                <select
                  className="sl modelpick"
                  aria-label="Model shown"
                  value={modelId}
                  onChange={(e) => {
                    params.set("model", e.target.value);
                    params.delete("version");
                    params.delete("alert");
                    setParams(params, { replace: true });
                  }}
                >
                  {models.map((x) => (
                    <option key={x.model_id} value={x.model_id}>
                      {x.name}: {x.band}
                      {x.health === null ? "" : `, health ${Math.round(x.health)}`}
                    </option>
                  ))}
                </select>
              )
            }
            facts={
              m ? (
                <>
                  Model{" "}
                  <Link
                    to={`/models/${m.id}/versions/${m.in_service?.version ?? m.latest.version}`}
                  >{`${m.name} v${m.in_service?.version ?? m.latest.version}`}</Link>
                  {m.runtime?.last_cycle
                    ? `, last scored ${formatDateTime(new Date(m.runtime.last_cycle))}`
                    : ", not scored yet"}
                  {!m.runtime
                    ? ". Not deployed"
                    : m.runtime.status !== "Running" &&
                      !m.runtime.settling_until && // the state above says it
                      `. ${m.runtime.status} since ${formatDateTime(new Date(m.runtime.since))}`}
                  {m.runtime?.reason &&
                    !m.runtime.settling_until &&
                    !(outage?.current && byOutage(m.runtime.reason)) && (
                      <span title={m.runtime.reason}>: {shortList(m.runtime.reason)}</span>
                    )}
                  {(m.open_reviews ?? 0) > 0 && ". Review requested"}
                </>
              ) : modelId ? (
                <span className="sec">
                  {model.isError ? "The model could not be read" : "Loading…"}
                </span>
              ) : inPreparation ? (
                "No model in service"
              ) : (
                "No model yet"
              )
            }
          />
        )}
        {open.some((x) => x.condition_active) && <SimilarCases of={{ asset_id: id }} />}
        <Tabs
          label="Analysis"
          value={tab}
          onChange={setTab}
          tabs={[
            { value: "trends", label: "Trends" },
            { value: "diagnosis", label: "Diagnosis" },
            { value: "forecast", label: "Time to limit" },
            {
              value: "sensors",
              label: loadingModel || latest.isLoading ? "Sensors" : `Sensors (${sensors.length})`,
            },
            ...(hasStartupRange(m) ? [{ value: "startup" as const, label: "Start-up" }] : []),
            {
              value: "loop",
              label: loopFindings ? `Control loop (${loopFindings})` : "Control loop",
            },
            { value: "maintenance", label: "Maintenance" },
            ...(alike.length > 0 || tab === "compare"
              ? [{ value: "compare" as const, label: "Compare" }]
              : []),
          ]}
          trailing={
            (tab === "loop" || tab === "compare" || (tab === "trends" && !!m)) && (
              <TimeRangePicker />
            )
          }
        />
        {tab === "loop" ? (
          <ControlLoopTab assetId={id} code={a.code} from={from} to={now} />
        ) : tab === "maintenance" ? (
          <MaintenanceTab assetId={id} code={a.code} />
        ) : tab === "compare" ? (
          <CompareTab assetId={id} alike={alike} />
        ) : modelId && !m ? (
          unread([model])
        ) : !m ? (
          <Panel>
            <Empty>
              {inPreparation ? "No model in service." : "No model yet."}{" "}
              {!inPreparation && may("models") && <Link to="/models">Build a model</Link>}
            </Empty>
          </Panel>
        ) : latest.isLoading || latest.error ? (
          unread([latest])
        ) : tab === "forecast" && !forecasts.data ? (
          unread([forecasts])
        ) : tab === "trends" ? (
          <>
            <DeviationPanel model={m} events={events} period={period} />
            <TrendsTab
              key={m.id}
              model={m}
              sensors={sensors}
              events={events}
              alarming={shownAlert?.tag ?? null}
            />
          </>
        ) : tab === "diagnosis" ? (
          <DiagnosisTab key={m.id} model={m} sensors={sensors} alert={shownAlert} />
        ) : tab === "forecast" ? (
          <ForecastTab
            key={`${m.id}-${tabAlert?.id}`}
            model={m}
            sensors={sensors}
            alert={tabAlert}
            last={
              (tabAlert === limitAlert
                ? forecast
                : statedForecast(forecasts.data ?? [], tabAlert)) ??
              openingForecast(forecasts.data ?? [], tabAlert)
            }
            stored={forecasts.data}
          />
        ) : tab === "startup" ? (
          <StartupTab key={m.id} model={m} alert={shownAlert} />
        ) : (
          <SensorsTab model={m} sensors={sensors} zoned={latest.data?.zoned ?? []} />
        )}
      </ChartGroup>
      {dialog === "ack" && <AckDialog alerts={unack} onClose={() => setDialog(null)} />}
      {dialog === "case" && caseCandidates.length > 0 && (
        <CaseDialog
          alerts={caseCandidates}
          assetId={id}
          assetLabel={`${a.code} ${a.name}`}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}

/** The page's header says it already. */
const byOutage = (reason: string) => reason.startsWith("Planned outage");

/** A reason that lists many tags, cut after the third; the whole is in its title. */
function shortList(reason: string): string {
  const parts = reason.split(", ");
  return parts.length > 4 ? `${parts.slice(0, 3).join(", ")} and ${parts.length - 3} more` : reason;
}

/**
 * Shaded on the DI and health trends (PDS §3.4): when the model was not scoring normally,
 * when it ran outside its training envelope, and everything since a pause or retirement
 * (PDS §4.3).
 */
/** The status the API gives runs of cycles scored outside the training envelope. */
const OUTSIDE_ENVELOPE = "Outside training envelope";

function scoringGaps(
  periods: readonly StatusPeriod[],
  runtime: ModelDetail["runtime"],
  rangeEnd: number,
): { from: number; to: number; reason: string; kind: "off" | "envelope" }[] {
  const out = periods.map((p) => ({
    from: Date.parse(p.start),
    to: Math.max(Date.parse(p.end), Date.parse(p.start) + 60_000),
    reason: p.reason ? `${p.status}: ${p.reason}` : p.status,
    kind: p.status === OUTSIDE_ENVELOPE ? ("envelope" as const) : ("off" as const),
  }));
  if (runtime && (runtime.status === "Paused" || runtime.status === "Out of service"))
    out.push({
      from: Date.parse(runtime.since),
      to: rangeEnd,
      reason: runtime.status,
      kind: "off",
    });
  return out;
}

/**
 * A sensor's periods out of scoring: shaded with the NE 107 status and rule, and bad data
 * (Failure) also marked on the time axis (PDS §3.4).
 */
function sensorGaps(unused: NonNullable<SensorTrend["unused"]>): {
  hatched: { from: number; to: number; reason: string }[];
  faults: { from: number; to: number; reason: string }[];
} {
  const rule = (r: string | null) => (r ? `, ${r.replace(/_/g, " ")}` : "");
  const spans = unused.map((u) => ({
    from: Date.parse(u.start),
    to: Date.parse(u.end) + 60_000, // the last unused cycle covers its minute
    status: u.status,
    reason: `Not used in scoring: ${u.status}${rule(u.rule)}`,
  }));
  return {
    hatched: spans.map(({ from, to, reason }) => ({ from, to, reason })),
    faults: spans
      .filter((u) => u.status === "Failure")
      .map(({ from, to, reason }) => ({
        from,
        to,
        reason: reason.replace("Not used in scoring: ", ""),
      })),
  };
}

/** Versions that can have scores: everything past training. */
const scored = (v: { status: string }) => !["Draft", "Training", "Failed"].includes(v.status);

/**
 * The model version whose scores the trends show (PDS SCR-03), kept in the URL: null for
 * the history as scored (each cycle by the version in service at the time).
 */
function useShownVersion(): [number | null, (version: number | null) => void] {
  const [params, setParams] = useSearchParams();
  const raw = Number(params.get("version"));
  const version = Number.isInteger(raw) && raw > 0 ? raw : null;
  const set = (next: number | null) =>
    setParams(
      (current) => {
        const out = new URLSearchParams(current);
        if (next === null) out.delete("version");
        else out.set("version", String(next));
        return out;
      },
      { replace: true },
    );
  return [version, set];
}

function DeviationPanel({
  model,
  events,
  period,
}: {
  model: ModelDetail | undefined;
  events: ChartEvent[];
  period: string;
}) {
  const group = useChartGroup()!;
  const { extent } = group;
  const shown = useSettledWindow(group.window);
  const [version, setVersion] = useShownVersion();
  const [measure, setMeasure] = useState<"di" | "health">("di");
  const id = model?.id;
  // The zoomed window is fetched at full resolution; the whole period once, for the overview.
  const scores = useQuery({
    queryKey: ["scores", id, "window", version, shown.from, shown.to],
    queryFn: ({ signal }) =>
      fetchScores(id!, new Date(shown.from), new Date(shown.to), 600, signal, version),
    enabled: !!id,
    placeholderData: keepPreviousData,
  });
  const overview = useQuery({
    queryKey: ["scores", id, "extent", version, extent.from, extent.to],
    queryFn: ({ signal }) =>
      fetchScores(id!, new Date(extent.from), new Date(extent.to), 320, signal, version),
    enabled: !!id,
  });
  const periods = useQuery({
    queryKey: ["models", id, "periods", version, extent.from, extent.to],
    queryFn: ({ signal }) =>
      fetchStatusPeriods(id!, new Date(extent.from), new Date(extent.to), version, signal),
    enabled: !!id,
  });
  const rule = model?.alert_rules.find((r) => r.kind === "di");
  const hatched = scoringGaps(periods.data ?? [], model?.runtime ?? null, extent.to);
  const di = scores.data ? trendPoints(scores.data, "di") : [];
  const health = scores.data ? trendPoints(scores.data, "health") : [];
  return (
    <Panel
      title={measure === "di" ? "Deviation Index" : "Health"}
      actions={
        <>
          <Seg
            label="Measure"
            value={measure}
            onChange={setMeasure}
            options={[
              { value: "di", label: "Deviation" },
              { value: "health", label: "Health" },
            ]}
          />
          {model && model.versions.some(scored) && (
            <select
              className="sl"
              aria-label="Model version shown"
              value={version ?? ""}
              onChange={(e) => setVersion(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">All versions, as scored</option>
              {model.versions.filter(scored).map((v) => (
                <option key={v.id} value={v.version}>
                  Version {v.version} only ({v.status.toLowerCase()})
                </option>
              ))}
            </select>
          )}
        </>
      }
    >
      {!id ? (
        <Empty>No model yet.</Empty>
      ) : (
        <>
          <Chart
            tools={<ChartControls group={group} />}
            from={extent.from}
            to={extent.to}
            height={240}
            yMin={0}
            yMax={measure === "health" ? 100 : undefined}
            unit={measure === "di" ? "%" : undefined}
            label={`${measure === "di" ? "Deviation Index" : "Health"}, ${period}`}
            hatched={hatched}
            events={events}
            zones={
              rule &&
              (measure === "di"
                ? diZones(rule.warning, rule.alert)
                : healthZones(rule.warning, rule.alert))
            }
            series={[
              measure === "di"
                ? { points: di, cls: "pv", name: "Deviation Index", unit: "%" }
                : { points: health, cls: "s4", name: "Health" },
            ]}
            limits={
              rule && measure === "di"
                ? [
                    { value: rule.warning, cls: "lw" },
                    { value: rule.alert, cls: "la" },
                  ]
                : []
            }
          />
          <ChartOverview
            group={group}
            points={overview.data ? trendPoints(overview.data, "di") : []}
            events={events}
            label="Deviation Index over the whole period"
          />
          <Legend
            items={[
              ...(measure === "di"
                ? [
                    { label: "Deviation" },
                    { cls: "w" as const, label: "Warning" },
                    { cls: "a" as const, label: "Alert" },
                  ]
                : [{ cls: "hp" as const, label: "Health" }]),
              { cls: "st-envelope", label: "Outside training envelope" },
              { cls: "st-off", label: "Not scored normally" },
            ]}
          />
          <EventLegend events={events.filter((e) => e.t >= extent.from && e.t <= extent.to)} />
          <EventList group={group} events={events} />
        </>
      )}
    </Panel>
  );
}

function sensorLabel(s: { source_name: string; description: string }) {
  return (
    <>
      <b>{shortTag(s.source_name)}</b> {plainDescription(s.source_name, s.description)}
    </>
  );
}

function TrendsTab({
  model,
  sensors,
  events,
  alarming,
}: {
  model: ModelDetail;
  sensors: SensorNow[];
  events: ChartEvent[];
  /** The sensor of the alert shown: charted first when nothing contributes, as in a start. */
  alarming: string | null;
}) {
  const group = useChartGroup()!;
  const { from, to } = group.extent;
  const shown = useSettledWindow(group.window);
  const [version] = useShownVersion();
  const [params] = useSearchParams();
  const asked = params.get("sensor");
  const ranked = useMemo(
    () =>
      sensors
        .filter((s) => s.used !== false && (s.contribution ?? 0) > 0)
        .sort((a, b) => (b.contribution ?? 0) - (a.contribution ?? 0)),
    [sensors],
  );
  const [picked, setPicked] = useState<string[] | null>(null);
  // The two largest when the page opens: the charts stay while the contributions change.
  const top = ranked.slice(0, 2).map((s) => s.source_name);
  const [opened] = useState(top);
  const first = opened.length ? opened : top;
  const named = sensors.some((s) => s.source_name === alarming) ? [alarming!] : [];
  const chosen = picked ?? (asked ? [asked] : first.length ? first : named);
  const zonesDrawn = sensors.some((s) => chosen.includes(s.source_name) && hasZones(s));
  const outputs = useQuery({
    queryKey: ["models", model.id, "outputs", chosen.join(","), version, shown.from, shown.to],
    queryFn: ({ signal }) =>
      fetchOutputs(
        model.id,
        chosen,
        new Date(shown.from),
        new Date(shown.to),
        400,
        version,
        signal,
      ),
    enabled: chosen.length > 0 && !!model.in_service,
    placeholderData: keepPreviousData,
  });
  const toggle = (name: string) => {
    const base = picked ?? chosen;
    setPicked(base.includes(name) ? base.filter((n) => n !== name) : [...base, name].slice(-4));
  };
  return (
    <>
      <Panel title="Largest contributors now">
        {ranked.length === 0 ? (
          <Empty>No contributions in the latest cycle.</Empty>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            {ranked.slice(0, 6).map((s) => {
              const on = chosen.includes(s.source_name);
              const share = Math.round((s.contribution ?? 0) * 100);
              return (
                <button
                  key={s.tag_id}
                  type="button"
                  className={`sel-btn${on ? " on" : ""}`}
                  aria-pressed={on}
                  onClick={() => toggle(s.source_name)}
                >
                  <span style={{ width: 320, minWidth: 0 }}>{sensorLabel(s)}</span>
                  <span className="bar8 grow">
                    <i style={{ width: `${share}%` }} />
                  </span>
                  <span className="num" style={{ width: 44, textAlign: "right" }}>
                    {share} %
                  </span>
                  <span
                    className="meta num"
                    style={{ width: 72, textAlign: "right", whiteSpace: "nowrap" }}
                  >
                    {s.z === null
                      ? ""
                      : `${s.z > 0 ? "▲" : "▼"} ${s.z > 0 ? "+" : "−"}${Math.abs(s.z).toFixed(1)}σ`}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </Panel>
      <Panel>
        {chosen.length === 0 ? (
          <Empty>Select a sensor to chart it.</Empty>
        ) : (
          <div className="col">
            {chosen.map((name) => {
              const s = sensors.find((x) => x.source_name === name);
              const t = outputs.data?.find((o) => o.source_name === name);
              const unused = sensorGaps(t?.unused ?? []);
              const actual = t ? trendPoints(t, "actual") : [];
              const pred = t ? trendPoints(t, "predicted") : [];
              const highest = Math.max(...[...actual, ...pred].map(([, v]) => v ?? -Infinity));
              const width = s?.sigma ? s.warning * s.sigma : null;
              const band =
                width === null
                  ? undefined
                  : pred
                      .filter((p): p is [number, number] => p[1] !== null)
                      .map(([tt, v]) => [tt, v - width, v + width] as [number, number, number]);
              return (
                <div key={name}>
                  <Chart
                    from={from}
                    to={to}
                    height={220}
                    yTitle={
                      s
                        ? `${shortTag(s.source_name)} ${plainDescription(s.source_name, s.description)}${s.unit ? `, ${s.unit}` : ""}`
                        : name
                    }
                    label={`${name} actual and predicted`}
                    band={band}
                    bandName="Expected band"
                    hatched={unused.hatched}
                    faults={unused.faults}
                    unit={s?.unit}
                    zones={s && zoneRanges(s)}
                    limits={s && zoneLimits(s, actual.length ? highest : undefined)}
                    events={events.filter(
                      (e) =>
                        e.kind === "deploy" ||
                        e.kind === "maintenance" ||
                        e.kind.startsWith("case") ||
                        e.title.includes(name) ||
                        e.title.includes("Deviation Index"),
                    )}
                    series={
                      t
                        ? [
                            {
                              points: actual,
                              cls: "pv1",
                              name: "Actual",
                              unit: s?.unit,
                            },
                            { points: pred, cls: "est", name: "Predicted", unit: s?.unit },
                          ]
                        : []
                    }
                  />
                </div>
              );
            })}
          </div>
        )}
        <Legend
          items={[
            { label: "Actual" },
            { cls: "ds", label: "Predicted" },
            { cls: "bx", label: "Expected band" },
            ...(zonesDrawn ? [{ cls: "z", label: "Vibration zone limits" }] : []),
            { cls: "st-off", label: "Not used in scoring" },
            { cls: "fx", label: "Bad data" },
          ]}
        />
      </Panel>
    </>
  );
}

export function DiagnosisTab({
  model,
  sensors,
  alert,
}: {
  model: ModelDetail;
  sensors: SensorNow[];
  /** The equipment's most urgent open alert, if any: its moment can be diagnosed. */
  alert?: Alert;
}) {
  // The latest cycle with data, or the alert's moment (PHI-001 §13.1: the evidence is
  // what was seen when it happened). The server matches the newest cycle with a DI at or
  // before the time asked, and says which cycle it was.
  const [when, setWhen] = useState<"latest" | "alert">("latest");
  const at = when === "alert" && alert ? alert.raised_at : null;
  const diag = useQuery({
    queryKey: ["models", model.id, "diagnosis", at ?? "latest"],
    queryFn: ({ signal }) => fetchDiagnosis(model.id, at, signal),
  });
  const [pick, setPick] = useState(0);
  const [done, setDone] = useState<Set<string>>(new Set());
  const modes = diag.data?.modes ?? [];
  const cur = modes[pick];
  const roleName = useRoleName(!!cur);
  const label = (role: string, source: string | null) =>
    sensors.find((x) => x.source_name === source)?.description || roleName(role);
  return (
    <div className="two">
      <Panel
        title="Failure modes that match"
        actions={
          <HowTo title="How the match is scored">
            The score is how well the sensors match the symptoms, not a probability. The order also
            counts how much of the deviation the symptoms explain.
          </HowTo>
        }
      >
        <div className="fbar">
          {alert && (
            <Seg
              label="Diagnose at"
              value={when}
              onChange={setWhen}
              options={[
                { value: "latest", label: "Latest data" },
                { value: "alert", label: `Alert A-${alert.id}` },
              ]}
            />
          )}
          {diag.data?.at && (
            <p className="meta" role="status">
              At {formatDateTime(new Date(diag.data.at))}
            </p>
          )}
        </div>
        {diag.isPending ? (
          <p className="sec s13">Loading…</p>
        ) : modes.length === 0 ? (
          <Empty>
            {diag.data?.note || "No failure modes are defined for this equipment type."}
          </Empty>
        ) : (
          <>
            {modes.slice(0, 6).map((mm, i) => {
              const score = Math.round(mm.score ?? 0);
              return (
                <button
                  key={mm.mode.id}
                  type="button"
                  className={`sel-btn${i === pick ? " on" : ""}`}
                  aria-pressed={i === pick}
                  onClick={() => setPick(i)}
                >
                  <span style={{ flex: 1 }}>
                    <b>{mm.mode.name}</b>
                  </span>
                  {!mm.insufficient_evidence && (
                    <span className="meta" style={{ width: 92, textAlign: "right" }}>
                      explains {Math.round(mm.explained * 100)} %
                    </span>
                  )}
                  {mm.insufficient_evidence ? (
                    // PHI-001 §11.1: under half the mode's weight could be evaluated
                    <span className="meta" style={{ width: 200, textAlign: "right" }}>
                      {mm.supported ? "Possible, not confirmed" : "Insufficient evidence"}
                    </span>
                  ) : (
                    <>
                      <span className="bar8" style={{ width: 140 }}>
                        <i style={{ width: `${score}%` }} />
                      </span>
                      <span className="num" style={{ width: 52, textAlign: "right" }}>
                        {`${score} %`}
                      </span>
                    </>
                  )}
                </button>
              );
            })}
            {cur && (
              <>
                <h3 className="pt" style={{ marginTop: 12 }}>
                  Symptoms of {cur.mode.name.toLowerCase()}{" "}
                  <span className="meta">ISO 14224 {cur.mode.iso_code}</span>
                </h3>
                <div className="tw">
                  <table className="tb">
                    <thead>
                      <tr>
                        <th>Symptom (role)</th>
                        <th>Expected</th>
                        <th className="r">Observed z</th>
                        <th className="r">Weight</th>
                        <th>Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {cur.symptoms.map((s, i) => (
                        <tr key={i}>
                          <td>{label(s.role, s.source_name)}</td>
                          <td>
                            {s.direction === "up"
                              ? "Rise"
                              : s.direction === "down"
                                ? "Fall"
                                : "Any"}
                          </td>
                          <td className="r num">
                            {s.z === null
                              ? "n/a"
                              : `${s.z > 0 ? "+" : "−"}${Math.abs(s.z).toFixed(1)}`}
                          </td>
                          <td className="r num">{s.weight}</td>
                          <td>
                            <Pill
                              tone={
                                s.result === "match"
                                  ? "neutral"
                                  : s.result === "not evaluated"
                                    ? "unknown"
                                    : "neutral"
                              }
                            >
                              {s.result === "match"
                                ? "Match"
                                : s.result === "partial"
                                  ? "Partial"
                                  : s.result === "no match"
                                    ? "No match"
                                    : "Not evaluated"}
                            </Pill>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </>
        )}
      </Panel>
      <Panel title="Recommended tasks">
        {cur?.mode.tasks.length ? (
          <div style={{ display: "flex", flexDirection: "column" }}>
            {cur.mode.tasks.map((t) => (
              <label key={t.description} className="chk">
                <input
                  type="checkbox"
                  checked={done.has(t.description)}
                  onChange={() => {
                    const n = new Set(done);
                    if (n.has(t.description)) n.delete(t.description);
                    else n.add(t.description);
                    setDone(n);
                  }}
                />
                <span>
                  {t.description} <span className="meta whole">{taskText(t)}</span>
                </span>
              </label>
            ))}
          </div>
        ) : (
          <Empty>No tasks for this mode.</Empty>
        )}
      </Panel>
    </div>
  );
}

/** Whether an alert is on the forecast's target: the DI (tagId null) or that sensor. */
const SCORING_CYCLE_MS = 60_000; // PHI-001 §8: every model is scored every 60 s

const REFERENCE_TEXT = {
  estimate_median: "median of the model's estimate over training",
  estimate_p90: "P90 of the model's estimate over training",
  sensor_median: "the sensor's training median",
} as const;

/** The plant's limits on a sensor: high for an upper limit, low for a lower one. Vibration
 * zone D is the limit of a sensor without an alarm limit. */
function plantLimits(sensor: SensorNow | undefined, direction: "up" | "down") {
  const up = direction === "up";
  return {
    alarm: (up ? sensor?.alarm_hi : sensor?.alarm_lo) ?? null,
    zone: (up && sensor?.zone_cd) || null,
    trip: (up ? sensor?.trip_hi : sensor?.trip_lo) ?? null,
  };
}

const PLANT_LIMIT = { alarm: "Alarm", zone: "Zone D", trip: "Trip" } as const;

const targetOf = (f: { target?: string; tag_id?: number | null }) =>
  f.target === "di" ? "di" : String(f.tag_id);

const openingDirection = (sensor: SensorNow | undefined): "up" | "down" => {
  const of = (direction: "up" | "down") => Object.values(plantLimits(sensor, direction));
  return of("up").every((v) => v === null) && of("down").some((v) => v !== null) ? "down" : "up";
};

export function ForecastTab({
  model,
  sensors,
  alert,
  last,
  stored = [],
}: {
  model: ModelDetail;
  sensors: SensorNow[];
  alert: Alert | undefined;
  last: Forecast | undefined;
  /** The forecasts of this model, newest first; without the readings they were fitted to. */
  stored?: readonly Forecast[];
}) {
  const client = useQueryClient();
  const [target, setTarget] = useState<string>(() => defaultTarget(sensors, alert, last));
  const [kind, setKind] = useState<"alert" | "warning">(
    last?.threshold_kind === "warning" ? "warning" : "alert",
  );
  const [series, setSeries] = useState<"corrected" | "actual" | "residual">(
    last && last.target !== "di" ? last.target : "corrected",
  );
  const [reference, setReference] = useState<Reference>(
    last?.reference_basis === "estimate_p90" ? "p90" : "median",
  );
  const ownLimit = last?.target !== "di" && last?.threshold_kind === "custom";
  const [limit, setLimit] = useState(ownLimit ? String(last.threshold) : "");
  const mayRun = useCan()("run_forecasts");
  const onSensor = target !== "di";
  const sensor = sensors.find((s) => String(s.tag_id) === target);
  const [direction, setDirection] = useState<"up" | "down">(() =>
    last && String(last.tag_id) === target ? last.direction : openingDirection(sensor),
  );
  const [windowDays, setWindowDays] = useState<number>(
    WINDOW_CHOICES.find((w) => w === last?.window_days) ?? 7,
  );
  const plant = plantLimits(sensor, direction);
  // A plant limit is in the sensor's units: it applies to the measured and the load-corrected
  // value, not to the residual. Without a choice it is the first of these that the tag has.
  const offered = (["alarm", "zone", "trip"] as const).filter(
    (k) => series !== "residual" && plant[k] !== null,
  );
  const [against, setAgainst] = useState<"alarm" | "zone" | "trip" | "custom" | null>(() => {
    if (ownLimit) return "custom";
    const kind = last?.threshold_kind;
    return kind === "trip" || kind === "zone" ? kind : null;
  });
  const sensorLimit =
    against === "custom" ? against : (offered.find((k) => k === against) ?? offered[0] ?? "custom");
  const typed = sensorLimit === "custom";
  const [openId, setOpenId] = useState(last?.id);
  const drawn = useQuery({
    queryKey: ["forecasts", "one", openId],
    queryFn: ({ signal }) => fetchForecast(openId!, signal),
    enabled: openId !== undefined,
    staleTime: 300_000,
    refetchInterval: 300_000, // its urgency and its words count from now
  });
  const settings = (): ForecastIn => ({
    model_id: model.id,
    target: onSensor ? series : "di",
    tag_id: onSensor ? Number(target) : null,
    threshold_kind: onSensor ? sensorLimit : kind,
    threshold: onSensor && typed ? readNumber(limit) : null,
    direction: onSensor ? direction : null,
    window_days: windowDays,
    // Only the alert's own forecast sets its urgency; an exploratory one does not.
    alert_id: forecastAlertId(alert, model.id, target, sensors),
    reference: onSensor && series === "corrected" ? reference : undefined,
  });
  // The settings of the forecast on screen: re-run each scoring cycle while it is viewed
  // (PHI-001 §12.3); the server returns the stored one until a new cycle is scored.
  const [viewing, setViewing] = useState<ForecastIn | null>(null);
  const run = useMutation({
    mutationFn: (body: ForecastIn) => runForecast(body),
    onSuccess: (f, body) => {
      if (targetOf(body) !== target) return; // another target was chosen meanwhile
      setViewing(body);
      if (f.id === openId) return;
      client.setQueryData(["forecasts", "one", f.id], f);
      setOpenId(f.id);
      void client.invalidateQueries({ queryKey: ["forecasts", model.id] });
      void client.invalidateQueries({ queryKey: ["alerts"] });
    },
  });
  const { mutate } = run;
  useEffect(() => {
    if (!viewing) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") mutate(viewing);
    }, SCORING_CYCLE_MS);
    return () => window.clearInterval(timer);
  }, [viewing, mutate]);
  const choose = (value: string) => {
    setTarget(value);
    setViewing(null);
    setDirection(openingDirection(sensors.find((s) => String(s.tag_id) === value)));
    setAgainst(null);
    setLimit("");
    setOpenId(stored.find((x) => targetOf(x) === value)?.id);
  };
  const f = openId === undefined ? undefined : drawn.data;
  const tagName = (id: number | null) =>
    shortTag(sensors.find((s) => s.tag_id === id)?.source_name ?? "Sensor value");
  const chart = f ? forecastChart(f) : null;
  const unit = sensors.find((s) => s.tag_id === f?.tag_id)?.unit;
  const toPts = (pts: [number, number | null][] | undefined): Pt[] => pts ?? [];
  return (
    <Panel
      title="Time to limit"
      actions={
        <>
          <HowTo title="Time to limit">
            The trend since the change began, extended to the limit. Load-corrected shows the sensor
            as if the load stayed at the reference load. Immediate, High and Medium: the early end
            of the 80 % interval is within 1, 7 or 30 days.
          </HowTo>
          {f && (
            <Pill tone={f.urgency === "Immediate" || f.urgency === "High" ? "warning" : "neutral"}>
              {f.urgency}
            </Pill>
          )}
          {mayRun && (
            <button
              className="btn btn-p"
              type="button"
              disabled={
                run.isPending ||
                !model.in_service ||
                (onSensor && typed && readNumber(limit) === null)
              }
              onClick={() => run.mutate(settings())}
            >
              {run.isPending ? "Running…" : "Run forecast"}
            </button>
          )}
        </>
      }
    >
      <div className="fline">
        <div className="fld">
          <label htmlFor="fc-t">Target</label>
          <select id="fc-t" className="sl" value={target} onChange={(e) => choose(e.target.value)}>
            <option value="di">Deviation Index</option>
            {sensors.map((s) => (
              <option key={s.tag_id} value={s.tag_id}>
                {shortTag(s.source_name)} {plainDescription(s.source_name, s.description)}
              </option>
            ))}
          </select>
        </div>
        {onSensor ? (
          <>
            <div className="fld">
              <label htmlFor="fc-s">Trend</label>
              <select
                id="fc-s"
                className="sl"
                value={series}
                onChange={(e) => setSeries(e.target.value as typeof series)}
              >
                <option value="corrected">Load-corrected</option>
                <option value="actual">Measured value</option>
                <option value="residual">Residual</option>
              </select>
            </div>
            {series === "corrected" && (
              <div className="fld">
                <label htmlFor="fc-r">Reference load</label>
                <select
                  id="fc-r"
                  className="sl"
                  value={reference}
                  onChange={(e) => setReference(e.target.value as Reference)}
                >
                  <option value="median">Typical (median)</option>
                  <option value="p90">High (P90)</option>
                </select>
              </div>
            )}
            <div className="fld">
              <label htmlFor="fc-d">Limit type</label>
              <select
                id="fc-d"
                className="sl"
                value={direction}
                onChange={(e) => setDirection(e.target.value as "up" | "down")}
              >
                <option value="up">Upper</option>
                <option value="down">Lower</option>
              </select>
            </div>
            {offered.length > 0 && (
              <div className="fld">
                <label htmlFor="fc-k">Limit</label>
                <select
                  id="fc-k"
                  className="sl"
                  value={sensorLimit}
                  onChange={(e) => setAgainst(e.target.value as typeof sensorLimit)}
                >
                  {offered.map((k) => (
                    <option key={k} value={k}>
                      {PLANT_LIMIT[k]} {formatEntered(plant[k]!)}
                      {sensor?.unit ? ` ${sensor.unit}` : ""}
                    </option>
                  ))}
                  <option value="custom">Other value</option>
                </select>
              </div>
            )}
            {typed && (
              <div className="fld">
                <label htmlFor="fc-l">
                  {offered.length ? "Value" : "Limit"}
                  {sensor?.unit ? ` (${sensor.unit})` : ""}
                </label>
                <input
                  id="fc-l"
                  className="in num"
                  inputMode="decimal"
                  placeholder={
                    series === "residual" ? "Residual limit" : "No plant limit on the tag"
                  }
                  value={limit}
                  onChange={(e) => setLimit(e.target.value)}
                />
                {limit.trim() && readNumber(limit) === null && (
                  <span className="err">{NUMBER_HINT}</span>
                )}
              </div>
            )}
          </>
        ) : (
          <div className="fld">
            <label htmlFor="fc-h">Threshold</label>
            <select
              id="fc-h"
              className="sl"
              value={kind}
              onChange={(e) => setKind(e.target.value as "alert" | "warning")}
            >
              <option value="alert">Alert limit</option>
              <option value="warning">Warning limit</option>
            </select>
          </div>
        )}
        <div className="fld">
          <label htmlFor="fc-w">Fit window</label>
          <select
            id="fc-w"
            className="sl"
            value={windowDays}
            onChange={(e) => setWindowDays(Number(e.target.value))}
          >
            {WINDOW_CHOICES.map((w) => (
              <option key={w} value={w}>
                {w === 1 ? "24 hours" : `${w} days`}
              </option>
            ))}
          </select>
        </div>
      </div>

      <Problems messages={run.isError ? errorMessages(run.error) : []} />
      {openId !== undefined && !f ? (
        unread([drawn])
      ) : !f || !chart ? (
        <Empty>
          Not run for{" "}
          {onSensor ? shortTag(sensor?.source_name ?? "this sensor") : "the Deviation Index"} yet.
        </Empty>
      ) : (
        <>
          <h3 className="pt">
            {f.target === "di" ? "Deviation Index" : tagName(f.tag_id)} to {limitName(f, unit)}
          </h3>
          {/* It looks ahead of the page's period, which ends now. */}
          <ChartGroup from={chart.from} to={chart.to}>
            <Chart
              from={chart.from}
              to={chart.to}
              height={260}
              label="Forecast"
              yTitle={
                f.target === "di"
                  ? "Deviation Index, %"
                  : f.target === "corrected"
                    ? `${tagName(f.tag_id)} at reference load`
                    : tagName(f.tag_id)
              }
              toolbar
              unit={f.target === "di" ? "%" : undefined}
              now={Date.parse(f.at)}
              series={[
                { points: toPts(chart.data.actual), cls: "pv1", name: "Measured" },
                { points: toPts(chart.data.predicted), cls: "est", name: "Projected" },
              ]}
              cone={chart.data.band}
              limits={[{ value: f.threshold, cls: "thr", label: "Threshold" }]}
              events={
                f.valid && f.median_h !== null
                  ? [
                      {
                        t: Date.parse(f.at) + f.median_h * 3_600_000,
                        kind: "forecast",
                        title: `Likely to reach ${limitName(f, unit)}`,
                        detail: crossingText(f),
                      },
                    ]
                  : undefined
              }
            />
          </ChartGroup>
          <Legend
            items={[
              {
                label:
                  f.target === "di"
                    ? "Deviation Index"
                    : f.target === "corrected"
                      ? "At reference load"
                      : f.target === "residual"
                        ? "Residual"
                        : "Measured value",
              },
              { cls: "ds", label: "Projection" },
              { cls: "cx", label: "80 % interval" },
            ]}
          />
          <p className="s13" style={{ marginTop: 8 }}>
            {f.valid && f.upper_h === 0
              ? "The limit is already passed."
              : f.summary.replace(/\.?$/, ".")}{" "}
            {f.onset_at && `The change began about ${formatDateTime(new Date(f.onset_at))}. `}
            Run {formatDateTime(new Date(f.created_at))}
            {f.alert_id ? ` for alert A-${f.alert_id}` : ", a trial"}, {methodText(f)}.
          </p>
          {f.reference_value !== null && f.reference_basis && (
            <p className="meta">
              Reference load: {REFERENCE_TEXT[f.reference_basis]},{" "}
              {Number(f.reference_value.toPrecision(5))}
              {unit ? ` ${unit}` : ""}.
            </p>
          )}
        </>
      )}
    </Panel>
  );
}

/** The zone of the value now; nothing for a tag without zones. */
function ZonePill({ of }: { of: ZonedTag }) {
  if (!hasZones(of)) return null;
  if (!of.zone) return <span className="sec">n/a</span>;
  const tone = of.zone === "D" ? "danger" : of.zone.startsWith("C") ? "warning" : "neutral";
  return <Pill tone={tone}>{of.zone}</Pill>;
}

function SensorsTab({
  model,
  sensors,
  zoned,
}: {
  model: ModelDetail;
  sensors: SensorNow[];
  /** Tags with vibration zones that the model does not use. */
  zoned: ZonedTag[];
}) {
  const health = useSensorHealth(model.asset_code);
  const mayExclude = useCan()("sensor_exclusion");
  const client = useQueryClient();
  const [excluding, setExcluding] = useState<SensorNow | null>(null);
  const end = useMutation({
    mutationFn: (exclusionId: number) => endExclusion(exclusionId),
    onSuccess: () =>
      void client.invalidateQueries({
        predicate: (q) => ["sensors", "models"].includes(String(q.queryKey[0])),
      }),
  });
  const version = model.in_service?.version ?? model.latest.version;
  const detail = model.versions.find((v) => v.version === version);
  const required = new Set(detail?.sensors.filter((s) => s.required).map((s) => s.tag_id) ?? []);
  const used = sensors.filter((s) => s.used !== false).length;
  const showZone = zoned.length > 0 || sensors.some(hasZones);
  const fmt = (v: number | null) =>
    v === null ? "n/a" : Math.abs(v) >= 100 ? v.toFixed(1) : v.toFixed(2);
  return (
    <Panel
      title={`Sensors in model ${model.name} v${version}`}
      actions={
        <span className="meta">
          {used} of {sensors.length} used this cycle
        </span>
      }
    >
      <div className="tw">
        <table className="tb">
          <thead>
            <tr>
              <th>Sensor</th>
              <th className="only-wide">Kind</th>
              <th>Unit</th>
              <th className="r">Actual</th>
              {showZone && <th>Zone</th>}
              <th className="r">Predicted</th>
              <th className="r">z</th>
              <th>Signal status (NE 107)</th>
              <th className="r">Actions</th>
            </tr>
          </thead>
          <tbody>
            {sensors.map((s) => {
              const h = health.data?.find((x) => x.tag_id === s.tag_id);
              const ne = NE107_CODE[s.dq_status];
              const exclusion = h?.exclusion;
              return (
                <tr key={s.tag_id}>
                  <td className="nm">
                    <b>{shortTag(s.source_name)}</b>{" "}
                    {plainDescription(s.source_name, s.description)}
                  </td>
                  <td className="only-wide">
                    <Badge>{required.has(s.tag_id) ? "Required" : "Monitored"}</Badge>
                  </td>
                  <td className="sec">{s.unit}</td>
                  <td className="r num">{fmt(s.actual)}</td>
                  {showZone && (
                    <td>
                      <ZonePill of={s} />
                    </td>
                  )}
                  <td className="r num">{fmt(s.predicted)}</td>
                  <td className="r num">
                    {s.z === null ? "n/a" : `${s.z > 0 ? "+" : "−"}${Math.abs(s.z).toFixed(1)}`}
                  </td>
                  <td className="nm">
                    <span className="ne">
                      {ne?.code && <span className={`diag ${ne.cls}`}>{ne.code}</span>}
                      {s.dq_status}
                      {exclusion
                        ? `, until ${formatDateTime(new Date(exclusion.expires_at)).slice(0, 6)}`
                        : ""}
                    </span>
                  </td>
                  <td className="r">
                    <Link
                      className="btn btn-g"
                      to={`?tab=trends&sensor=${encodeURIComponent(s.source_name)}`}
                    >
                      Chart
                    </Link>{" "}
                    {!mayExclude ? null : exclusion ? (
                      <button
                        className="btn btn-s"
                        type="button"
                        disabled={end.isPending}
                        onClick={() => end.mutate(exclusion.id)}
                      >
                        End
                      </button>
                    ) : (
                      <button className="btn btn-s" type="button" onClick={() => setExcluding(s)}>
                        Exclude
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
            {zoned.map((s) => (
              <tr key={s.tag_id}>
                <td className="nm">
                  <b>{shortTag(s.source_name)}</b> {plainDescription(s.source_name, s.description)}
                </td>
                <td className="only-wide">
                  <Badge>Not in the model</Badge>
                </td>
                <td className="sec">{s.unit}</td>
                <td className="r num">{fmt(s.actual)}</td>
                <td>
                  <ZonePill of={s} />
                </td>
                <td className="r num">n/a</td>
                <td className="r num">n/a</td>
                <td />
                <td />
              </tr>
            ))}
          </tbody>
        </table>
        {sensors.length === 0 && <Empty>The model has not scored a cycle yet.</Empty>}
      </div>
      {excluding && (
        <ExcludeDialog
          tagId={excluding.tag_id}
          name={excluding.source_name}
          coverage={`Coverage drops to ${used - 1} of ${sensors.length}${(used - 1) / sensors.length >= 0.7 ? ", still above the 70 % needed to score." : ", below the 70 % needed to score: the model will stop scoring."}`}
          onClose={() => setExcluding(null)}
        />
      )}
    </Panel>
  );
}
