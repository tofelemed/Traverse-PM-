import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { fetchAllAssets, fetchAssetTags } from "../../api/assets";
import { fetchLibrary } from "../../api/diagnostics";
import type { Maintenance } from "../../api/maintenance";
import type { Outage } from "../../api/outages";
import { fetchCoverage, fetchRoles, fetchTagTrend } from "../../api/registry";
import { ApiError } from "../../api/client";
import {
  changeVersion,
  fetchJob,
  fetchModels,
  previewTrainingData,
  requestApproval,
  saveAlertRules,
  saveModel,
  startTraining,
} from "../../api/models";
import type { ModelDetail } from "../../api/types";
import { chartEvents } from "../../app/chartEvents";
import { formatDateTime, formatDay, nameBeside } from "../../app/format";
import { normalSince, useMaintenance } from "../../app/maintenance";
import { useOutagesOver } from "../../app/outages";
import { useAnnounce } from "../../app/liveContext";
import { Chart, Legend, type Pt } from "../../components/Chart";
import { ChartGroup, EventLegend } from "../../components/ChartGroup";
import { useChartGroup, useSettledWindow } from "../../components/chartModel";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { TrendChart } from "../../components/TrendChart";
import { FilterBar, FilterSelect } from "../../components/filters";
import { HowTo, KeyValues } from "../../components/ui";
import { Skeleton } from "../../components/Skeleton";
import { ModeCoverage } from "../../components/ModeCoverage";
import { unread } from "../../components/unread";
import {
  type BuilderDraft,
  type DraftPeriod,
  alertRules,
  applyTemplate,
  clusterSummary,
  dutyMovedByFaults,
  dutySensors,
  isAngleTag,
  fromLocalInput,
  inService,
  leftOutOf,
  nothingLeft,
  timeLeft,
  newDraft,
  share,
  stepProblems,
  toDefinition,
  toLocalInput,
  trainingTrend,
  validationReport,
  withProposedLimits,
  withinHistory,
  withDefaultRules,
  withRules,
} from "./builderModel";
import { NumberInput } from "../../components/NumberInput";
import { FalseAlertPanel } from "./FalseAlerts";
import { LimitFields } from "./LimitFields";
import { sameLimits } from "./modelsModel";
import { ShadowSummary } from "./Shadow";
import { ValidationReportTable } from "./ValidationReport";
import { timeZoneLabel } from "../../app/timeRange";

export interface StepProps {
  draft: BuilderDraft;
  setDraft: (draft: BuilderDraft) => void;
  model: ModelDetail | undefined;
  go: (step: number) => void;
  saved: (model: ModelDetail, draft: BuilderDraft, step: number) => void;
  done: (version: number) => void;
}

function problemsOf(error: unknown): string[] {
  if (error instanceof ApiError && Array.isArray(error.problem.problems))
    return error.problem.problems.map(String);
  return error instanceof Error ? [error.message] : [];
}

/** Back / Next with the step's problems listed (PDS §6: say what is wrong and where). */
function StepFooter({
  step,
  problems,
  go,
  next,
  nextLabel = "Next",
  busy = false,
  error,
  blocked = null,
}: {
  step: number;
  problems: string[];
  blocked?: string | null; // said at once, not only after Next
  go: (step: number) => void;
  next?: () => void;
  nextLabel?: string;
  busy?: boolean;
  error?: unknown;
}) {
  const [tried, setTried] = useState(false);
  const shown = [...(blocked ? [blocked] : []), ...(tried ? problems : []), ...problemsOf(error)];
  return (
    <div className="builder-foot">
      {shown.length > 0 && (
        <ul role="alert" className="err builder-problems">
          {shown.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <div className="builder-buttons">
        {step > 1 && (
          <button type="button" className="btn btn-s" onClick={() => go(step - 1)}>
            Back
          </button>
        )}
        {next && (
          <button
            type="button"
            className="btn btn-p"
            disabled={busy || !!blocked}
            onClick={() => {
              setTried(true);
              if (!problems.length) next();
            }}
          >
            {busy ? "Working…" : nextLabel}
          </button>
        )}
      </div>
    </div>
  );
}

/** One step. Its title is already marked in the steps above, so it is only read out here. */
function Step({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="pnl" aria-label={title}>
      <h2 className="sr">{title}</h2>
      {actions}
      {children}
    </section>
  );
}

// ------------------------------------------------------------------ 1 asset and sensors

export function StepAsset({ draft, setDraft, model, go }: StepProps) {
  const assets = useQuery({
    queryKey: ["assets", "all"],
    queryFn: ({ signal }) => fetchAllAssets(signal),
    enabled: !model,
  });
  const tags = useQuery({
    queryKey: ["tags", draft.asset],
    queryFn: ({ signal }) => fetchAssetTags(draft.asset, signal),
    enabled: !!draft.asset,
  });
  const models = useQuery({
    queryKey: ["models", "list"],
    queryFn: ({ signal }) => fetchModels(signal),
    enabled: !model,
  });
  const roles = useQuery({ queryKey: ["roles"], queryFn: ({ signal }) => fetchRoles(signal) });
  const roleName = (code: string) =>
    roles.data?.find((r) => r.code === code)?.name ?? code.replace(/_/g, " ");
  const taken = !model
    ? models.data?.find((m) => m.asset_code === draft.asset && m.name === draft.name.trim())
    : undefined;
  const chosen = new Map(draft.sensors.map((s) => [s.tag, s]));
  const mapped = (tags.data ?? []).filter((t) => t.role !== null && !isAngleTag(t)).length;

  function toggle(tag: string, on: boolean) {
    const sensors = on
      ? [...draft.sensors, { tag, required: false }]
      : draft.sensors.filter((s) => s.tag !== tag);
    setDraft(withDefaultRules({ ...draft, sensors }));
  }

  function require(tag: string, required: boolean) {
    setDraft({
      ...draft,
      sensors: draft.sensors.map((s) => (s.tag === tag ? { ...s, required } : s)),
    });
  }

  return (
    <>
      <Step title="Equipment and sensors">
        <div className="fline">
          {model ? null : (
            <>
              <label className="fld">
                <span>Equipment</span>
                <select
                  className="in"
                  value={draft.asset}
                  onChange={(e) => setDraft({ ...newDraft(e.target.value), name: draft.name })}
                >
                  <option value="">Choose…</option>
                  {(assets.data ?? [])
                    .filter((a) => a.level === "equipment" || a.level === "component")
                    .map((a) => (
                      <option key={a.id} value={a.code}>
                        {a.code} {nameBeside(a.code, a.name)}
                      </option>
                    ))}
                </select>
              </label>
              <label className="fld">
                <span>Model name</span>
                <input
                  className="in"
                  value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                />
              </label>
            </>
          )}
          <label className="fld grow">
            <span>Description</span>
            <input
              className="in"
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </label>
        </div>
        {draft.asset &&
          (!tags.data ? (
            unread([tags])
          ) : (
            <>
              <div className="builder-row">
                <span className="count">
                  {draft.sensors.length} of {tags.data.length} tags selected
                </span>
                <button
                  type="button"
                  className="btn btn-s btn-sm"
                  disabled={!mapped}
                  onClick={() => setDraft(applyTemplate(draft, tags.data))}
                >
                  Apply equipment-type template ({mapped} tags)
                </button>
              </div>
              <table className="tb">
                <caption className="sr">Tags of {draft.asset}</caption>
                <thead>
                  <tr>
                    <th scope="col">Use</th>
                    <th scope="col">Tag</th>
                    <th scope="col">Description</th>
                    <th scope="col">Unit</th>
                    <th scope="col">Role</th>
                    <th
                      scope="col"
                      title="The model scores only while every required sensor is usable"
                    >
                      Required
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {tags.data.map((t) => {
                    const pick = chosen.get(t.source_name);
                    return (
                      <tr key={t.id}>
                        <td title={isAngleTag(t) ? "An angle cannot be a model input" : undefined}>
                          <input
                            type="checkbox"
                            aria-label={`Use ${t.source_name}`}
                            checked={!!pick}
                            disabled={isAngleTag(t) && !pick}
                            onChange={(e) => toggle(t.source_name, e.target.checked)}
                          />
                        </td>
                        <td>{t.source_name}</td>
                        <td>{t.description}</td>
                        <td>{t.unit}</td>
                        <td>{t.role ? roleName(t.role) : "—"}</td>
                        <td>
                          {isAngleTag(t) && !pick ? (
                            <span className="meta">Trends only</span>
                          ) : (
                            <input
                              type="checkbox"
                              aria-label={`${t.source_name} required`}
                              checked={!!pick?.required}
                              disabled={!pick}
                              onChange={(e) => require(t.source_name, e.target.checked)}
                            />
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </>
          ))}
        {taken && (
          <p role="alert">
            {taken.asset_code} already has a model named “{taken.name}”. Choose another name, or{" "}
            <Link to={`/models/${taken.id}/build/1`}>build a new version of it</Link>.
          </p>
        )}
      </Step>
      {draft.sensors.length > 0 && tags.data && (
        <ModeCoverage
          asset={draft.asset}
          tagIds={tags.data.filter((t) => chosen.has(t.source_name)).map((t) => t.id)}
        />
      )}
      <StepFooter
        step={1}
        problems={[
          ...stepProblems(1, draft),
          ...(taken ? [`${taken.asset_code} already has a model named “${taken.name}”`] : []),
        ]}
        go={go}
        next={() => go(2)}
      />
    </>
  );
}

// ------------------------------------------------------------------ 2 periods

const DAY_MS = 86_400_000;

function PeriodFields({
  label,
  value,
  onChange,
}: {
  label: string;
  value: DraftPeriod;
  onChange: (value: DraftPeriod) => void;
}) {
  return (
    <div className="fg" style={{ flex: 1 }} role="group" aria-label={label}>
      <label className="fld">
        <span>{label}: from</span>
        <input
          className="in"
          type="datetime-local"
          value={value.start}
          onChange={(e) => onChange({ ...value, start: e.target.value })}
        />
      </label>
      <label className="fld">
        <span>to</span>
        <input
          className="in"
          type="datetime-local"
          value={value.end}
          onChange={(e) => onChange({ ...value, end: e.target.value })}
        />
      </label>
    </div>
  );
}

function PeriodChart({
  draft,
  work,
  outages,
  tagId,
  name,
  unit,
  from,
  to,
}: {
  draft: BuilderDraft;
  work: Maintenance[];
  outages: Outage[];
  tagId: number;
  name: string;
  unit: string;
  from: number;
  to: number;
}) {
  return (
    <ChartGroup from={from} to={to}>
      <PeriodChartBody
        draft={draft}
        work={work}
        outages={outages}
        tagId={tagId}
        name={name}
        unit={unit}
      />
    </ChartGroup>
  );
}

function PeriodChartBody({
  draft,
  work,
  outages,
  tagId,
  name,
  unit,
}: {
  draft: BuilderDraft;
  work: Maintenance[];
  outages: Outage[];
  tagId: number;
  name: string;
  unit: string;
}) {
  const group = useChartGroup()!;
  const shown = useSettledWindow(group.window);
  const trend = useQuery({
    queryKey: ["tags", tagId, "trend", shown.from, shown.to],
    queryFn: ({ signal }) =>
      fetchTagTrend(
        tagId,
        new Date(shown.from).toISOString(),
        new Date(shown.to).toISOString(),
        400,
        signal,
      ),
    placeholderData: keepPreviousData,
  });
  // A gap of more than three steps (or three hours) is no data stored: the line breaks there.
  const points: Pt[] = [];
  const ts = trend.data?.ts ?? [];
  const gapAfter = 3 * Math.max((shown.to - shown.from) / 400, 3_600_000);
  let gaps = 0;
  ts.forEach((t, i) => {
    const at = Date.parse(t);
    if (i > 0 && at - points.at(-1)![0] > gapAfter) {
      points.push([at - 1, null]);
      gaps += 1;
    }
    points.push([at, trend.data!.mean[i] ?? null]);
  });
  const period = (p: DraftPeriod, label: string, cls: "train" | "hold") => {
    const s = fromLocalInput(p.start).getTime();
    const e = fromLocalInput(p.end).getTime();
    return Number.isFinite(s) && Number.isFinite(e) && e > s
      ? [{ from: s, to: e, label, cls }]
      : [];
  };
  const periods = [
    ...draft.training.flatMap((p, i) =>
      period(
        p,
        draft.training.length > 1 ? `Training period ${i + 1}` : "Training period",
        "train",
      ),
    ),
    ...period(draft.validation, "Validation period", "hold"),
  ];
  const removed = leftOutOf(draft, work, outages);
  const hatched = [
    ...removed.maintenance.map((r) => ({ ...r, reason: "Left out for maintenance" })),
    ...removed.outages.map((r) => ({ ...r, reason: `Planned outage: ${r.reason}` })),
  ];
  const events = chartEvents({ maintenance: work, now: group.extent.to });
  return (
    <>
      <Chart
        from={group.extent.from}
        to={group.extent.to}
        height={230}
        toolbar
        yTitle={unit ? `${name}, ${unit}` : name}
        unit={unit}
        label="The sensor over the stored history, with the training and validation periods marked"
        periods={periods}
        hatched={hatched}
        events={events}
        series={[{ points, cls: "pv1", name: "Hourly mean", unit }]}
      />
      <Legend
        items={[
          { cls: "bx", label: "Training" },
          { cls: "hx-hold", label: "Validation" },
          ...(hatched.length
            ? [{ cls: "st-off", label: "Left out for maintenance or an outage" }]
            : []),
          ...(gaps > 0 ? [{ label: "Gaps in the line: no data stored" }] : []),
        ]}
      />
      <EventLegend events={events} />
    </>
  );
}

export function StepPeriods({ draft, setDraft, go }: StepProps) {
  const tags = useQuery({
    queryKey: ["tags", "asset", draft.asset],
    queryFn: ({ signal }) => fetchAssetTags(draft.asset, signal),
    enabled: !!draft.asset,
  });
  const coverage = useQuery({
    queryKey: ["tags", "coverage"],
    queryFn: ({ signal }) => fetchCoverage(signal),
  });
  const maintenance = useMaintenance(tags.data?.[0]?.asset_id);
  const work = maintenance.data ?? [];
  const changedAt = normalSince(work);
  const byName = new Map((tags.data ?? []).map((t) => [t.source_name, t]));
  const cov = new Map((coverage.data ?? []).map((c) => [c.tag_id, c]));
  const used = draft.sensors.map((s) => ({ ...s, tag: byName.get(s.tag) })).filter((s) => s.tag);
  const lead = used.find((s) => s.required) ?? used[0];
  const spans = used.map((s) => cov.get(s.tag!.id)).filter(Boolean) as {
    first_ts: string;
    last_ts: string;
  }[];
  const [now] = useState(() => Date.now());
  const from = spans.length
    ? Math.min(...spans.map((c) => Date.parse(c.first_ts)))
    : now - 180 * DAY_MS;
  const to = spans.length ? Math.max(...spans.map((c) => Date.parse(c.last_ts))) : now;
  const outages =
    useOutagesOver(
      coverage.data && tags.data?.[0]?.asset_id, // not before the stored history is known
      new Date(from).toISOString(),
    ).data ?? [];
  const leftOut = leftOutOf(draft, work, outages);
  const removed = [...leftOut.maintenance, ...leftOut.outages];
  const cycles = (p: DraftPeriod) => {
    const [start, end] = [fromLocalInput(p.start).getTime(), fromLocalInput(p.end).getTime()];
    const ms = timeLeft(start, end, removed);
    return ms > 0 && draft.cycleS >= 1 ? Math.floor(ms / 1000 / draft.cycleS) : 0;
  };
  const trainCycles = draft.training.reduce((a, p) => a + cycles(p), 0);
  // A new model starts from the history there is, until a period is chosen.
  const fitted =
    spans.length && !maintenance.isLoading
      ? withinHistory(
          draft,
          Math.max(changedAt ?? 0, ...spans.map((c) => Date.parse(c.first_ts))),
          Math.min(...spans.map((c) => Date.parse(c.last_ts))),
        )
      : draft;
  useEffect(() => {
    if (fitted !== draft) setDraft(fitted);
  }, [fitted, draft, setDraft]);
  const day = (iso: string) => formatDay(new Date(iso));
  const covers = (c: { first_ts: string; last_ts: string } | undefined) => {
    if (!c) return false;
    const need = [...draft.training, draft.validation].flatMap((p) => [
      fromLocalInput(p.start).getTime(),
      fromLocalInput(p.end).getTime(),
    ]);
    return need.every(
      (t) =>
        !Number.isFinite(t) ||
        (t >= Date.parse(c.first_ts) - 3_600_000 && t <= Date.parse(c.last_ts) + 3_600_000),
    );
  };
  const setTraining = (i: number, value: DraftPeriod) =>
    setDraft({ ...draft, training: draft.training.map((q, j) => (j === i ? value : q)) });
  return (
    <>
      <section className="pnl" aria-label="Training period">
        <div className="pnlh">
          <span className="pt">Training and validation periods</span>
          <span className="meta">
            {lead
              ? `${lead.tag!.description || lead.tag!.source_name}, stored history`
              : "Choose sensors first"}
          </span>
        </div>
        {lead && (
          <PeriodChart
            draft={draft}
            work={work}
            outages={outages}
            tagId={lead.tag!.id}
            name={lead.tag!.source_name}
            unit={lead.tag!.unit}
            from={from}
            to={to}
          />
        )}
        {changedAt !== null && changedAt > fromLocalInput(draft.training[0]!.start).getTime() && (
          <p className="form-warning" role="status">
            Maintenance changed what is normal on {formatDay(new Date(changedAt))}. Train on
            operation after it.
          </p>
        )}
        {draft.training.map((p, i) => (
          <div key={i} className="fline" style={{ marginTop: 12 }}>
            <div className="fld">
              <label htmlFor={`tp-s-${i}`}>
                Training from{draft.training.length > 1 ? ` (${i + 1})` : ""}
              </label>
              <input
                id={`tp-s-${i}`}
                className="in"
                type="datetime-local"
                value={p.start}
                onChange={(e) => setTraining(i, { ...p, start: e.target.value })}
              />
            </div>
            <div className="fld">
              <label htmlFor={`tp-e-${i}`}>Training to</label>
              <input
                id={`tp-e-${i}`}
                className="in"
                type="datetime-local"
                value={p.end}
                onChange={(e) => setTraining(i, { ...p, end: e.target.value })}
              />
            </div>
            {i === 0 ? (
              <>
                <div className="fld">
                  <label htmlFor="vp-s">Validation from</label>
                  <input
                    id="vp-s"
                    className="in"
                    type="datetime-local"
                    value={draft.validation.start}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        validation: { ...draft.validation, start: e.target.value },
                      })
                    }
                  />
                </div>
                <div className="fld">
                  <label htmlFor="vp-e">Validation to</label>
                  <input
                    id="vp-e"
                    className="in"
                    type="datetime-local"
                    value={draft.validation.end}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        validation: { ...draft.validation, end: e.target.value },
                      })
                    }
                  />
                </div>
                <div className="fld" style={{ width: 120 }}>
                  <label htmlFor="tp-c">Scoring cycle (s)</label>
                  <NumberInput
                    id="tp-c"
                    value={draft.cycleS}
                    onChange={(cycleS) => setDraft({ ...draft, cycleS: cycleS ?? NaN })}
                  />
                </div>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-g btn-sm"
                onClick={() =>
                  setDraft({ ...draft, training: draft.training.filter((_, j) => j !== i) })
                }
              >
                Remove period {i + 1}
              </button>
            )}
          </div>
        ))}
        <div className="fline" style={{ marginBottom: 0 }}>
          <button
            type="button"
            className="btn btn-s"
            onClick={() =>
              setDraft({ ...draft, training: [...draft.training, { start: "", end: "" }] })
            }
          >
            Add another training period
          </button>
          <span className="meta">
            Times are in {timeZoneLabel()}. {trainCycles.toLocaleString()} training and{" "}
            {cycles(draft.validation).toLocaleString()} validation cycles.
          </span>
        </div>
      </section>
      <section className="pnl" aria-label="History available">
        <div className="pnlh">
          <span className="pt">History available</span>
          <Link className="btn btn-s btn-sm" to="/setup/history?upload=1">
            Upload more
          </Link>
        </div>
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th scope="col">Sensor</th>
                <th scope="col">Stored history</th>
                <th scope="col">Covers both periods</th>
              </tr>
            </thead>
            <tbody>
              {used.map((s) => {
                const c = cov.get(s.tag!.id);
                const ok = covers(c);
                return (
                  <tr key={s.tag!.id}>
                    <td>{s.tag!.source_name}</td>
                    <td>
                      {c
                        ? `${day(c.first_ts)} to ${day(c.last_ts)}`
                        : coverage.isSuccess
                          ? "No history"
                          : coverage.isError
                            ? "Could not be read"
                            : "Checking…"}
                    </td>
                    <td>
                      {coverage.isSuccess && (
                        <span className={`pill${ok ? "" : " p-warning"}`}>
                          <span className="d" />
                          {ok ? "Yes" : "No"}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      <StepFooter
        step={2}
        problems={stepProblems(2, draft)}
        blocked={nothingLeft(draft, work, outages)}
        go={go}
        next={() => go(3)}
      />
    </>
  );
}

// ------------------------------------------------------------------ 3 cleanse

export function StepCleanse({ draft, setDraft, model, go, saved }: StepProps) {
  const client = useQueryClient();
  const mode = { modeFilters: draft.modeFilters, settleMin: draft.settleMin ?? 0 };
  const [applied, setApplied] = useState(mode);
  const [sensor, setSensor] = useState<string | null>(null);
  const tags = useQuery({
    queryKey: ["tags", draft.asset],
    queryFn: ({ signal }) => fetchAssetTags(draft.asset, signal),
  });
  const assets = useQuery({
    queryKey: ["assets", "all"],
    queryFn: ({ signal }) => fetchAllAssets(signal),
  });
  const type = assets.data?.find((a) => a.code === draft.asset)?.asset_type;
  const library = useQuery({
    queryKey: ["library", type],
    queryFn: ({ signal }) => fetchLibrary(type!, false, signal),
    enabled: !!type,
  });
  const definition = useMemo(() => toDefinition({ ...draft, ...applied }, false), [draft, applied]);
  const preview = useQuery({
    queryKey: ["training-data", JSON.stringify(definition)],
    queryFn: ({ signal }) => previewTrainingData(definition, 600, signal),
    staleTime: Infinity,
    retry: false,
  });
  const dirty = JSON.stringify(applied) !== JSON.stringify(mode);
  const train = useMutation({
    mutationFn: async () => {
      const withRules = !inService(model);
      const savedModel = await saveModel(toDefinition(draft, withRules));
      const started = await startTraining(savedModel.id, !!draft.healthyConfirmed);
      return { savedModel, jobId: started.job_id };
    },
    onSuccess: ({ savedModel, jobId }) => {
      void client.invalidateQueries({ queryKey: ["models"] });
      saved(savedModel, { ...draft, jobId }, 4);
    },
  });

  const data = preview.data;
  const removed = data ? data.cycles - data.retained : 0;
  const clusters = clusterSummary(data?.clusters ?? []);
  const exclusions = draft.exclusions ?? [];
  const duty = dutySensors(draft);
  const movedByFaults = dutyMovedByFaults(duty, tags.data ?? [], library.data ?? []);
  function setExclusions(next: DraftPeriod[]) {
    setDraft({ ...draft, exclusions: next });
  }
  function exclude(from: number, to: number) {
    setExclusions([
      ...exclusions,
      { start: toLocalInput(new Date(from)), end: toLocalInput(new Date(to)) },
    ]);
  }
  const flagged = data?.sensors.filter((s) => s.flagged) ?? [];
  const problems = [
    ...stepProblems(3, draft),
    ...(dirty ? ["Apply the operating-mode filters first"] : []),
    ...(data?.blocked ? [data.blocked] : []),
    ...(preview.isError ? problemsOf(preview.error) : []),
    ...(draft.healthyConfirmed
      ? []
      : ["Confirm the equipment was healthy in the training periods"]),
  ];

  const shown = data && sensor && sensor in data.values ? sensor : data?.sensors[0]?.source_name;
  const trend = useMemo(() => (data && shown ? trainingTrend(data, shown) : null), [data, shown]);

  return (
    <Step title="Cleanse data">
      <fieldset className="builder-filters">
        <legend>
          Operating mode
          <HowTo title="Operating mode" label="About the operating mode">
            Only cycles that satisfy every filter are used, for example K101.II1001.PV &gt; 120
            (motor running). The settling time after a start is left out.
          </HowTo>
        </legend>
        {draft.modeFilters.map((f, i) => (
          <div key={i} className="builder-row">
            <label className="fld builder-wide">
              <span>Filter {i + 1}</span>
              <input
                className="in mono"
                value={f}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    modeFilters: draft.modeFilters.map((g, j) => (j === i ? e.target.value : g)),
                  })
                }
              />
            </label>
            <button
              type="button"
              className="btn btn-s btn-sm"
              onClick={() =>
                setDraft({ ...draft, modeFilters: draft.modeFilters.filter((_, j) => j !== i) })
              }
            >
              Remove filter {i + 1}
            </button>
          </div>
        ))}
        <div className="builder-row">
          <label className="fld fld-inline">
            <span>Add a filter on</span>
            <select
              className="in"
              value=""
              onChange={(e) =>
                e.target.value &&
                setDraft({ ...draft, modeFilters: [...draft.modeFilters, `${e.target.value} > 0`] })
              }
            >
              <option value="">Choose a tag…</option>
              {(tags.data ?? []).map((t) => (
                <option key={t.id} value={t.source_name}>
                  {t.source_name} {t.description}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn btn-s btn-sm"
            disabled={!dirty}
            onClick={() => setApplied(mode)}
          >
            Apply filters
          </button>
          <label className="fld fld-inline" htmlFor="settle-min">
            <span>Settling time after a start (min)</span>
            <NumberInput
              id="settle-min"
              value={draft.settleMin ?? 0}
              onChange={(settleMin) => setDraft({ ...draft, settleMin: settleMin ?? NaN })}
            />
          </label>
        </div>
      </fieldset>
      <fieldset className="builder-filters">
        <legend>
          Duty sensors
          <HowTo title="Duty sensors" label="About duty sensors">
            Choose what the process sets, such as flow or speed. A cycle outside the range seen in
            training is not scored. Do not choose a sensor that a fault would move.
          </HowTo>
        </legend>
        <div className="builder-row">
          {draft.sensors.map((s) => (
            <label key={s.tag} className="chk">
              <input
                type="checkbox"
                checked={duty.includes(s.tag)}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    dutySensors: e.target.checked
                      ? [...duty, s.tag]
                      : duty.filter((t) => t !== s.tag),
                  })
                }
              />
              {s.tag}
            </label>
          ))}
        </div>
        {movedByFaults.map((d) => (
          <p key={d.tag} className="form-warning" role="status">
            {d.tag} is a symptom of {d.modes}. Scoring would stop as that fault grows.
          </p>
        ))}
      </fieldset>

      {preview.isPending ? (
        <Skeleton rows={6} />
      ) : !data ? null : (
        <>
          <FilterBar label="Sensor shown">
            <FilterSelect
              wide
              label="Sensor"
              all={null}
              value={shown ?? ""}
              options={data.sensors.map((s) => s.source_name)}
              onChange={setSensor}
            />
            <span className="meta">Drag across the trend to exclude a period.</span>
          </FilterBar>
          {trend && (
            <TrendChart
              title={`Training data of ${shown}`}
              group="builder"
              data={{ actual: trend.points, excluded: trend.excluded }}
              settings={{
                from: trend.from,
                to: trend.to,
                unit: tags.data?.find((t) => t.source_name === shown)?.unit ?? "",
                actualName: shown,
                selecting: true,
              }}
              onSelect={exclude}
            />
          )}
          <table className="tb">
            <caption>Cleansing rules applied</caption>
            <thead>
              <tr>
                <th scope="col">Rule</th>
                <th scope="col">Definition</th>
                <th scope="col" className="num">
                  Effect
                </th>
              </tr>
            </thead>
            <tbody>
              {!!data.maintenance?.length && (
                <tr>
                  <th scope="row">Maintenance</th>
                  <td>From the fault to the end of the work</td>
                  <td className="num">
                    {data.maintenance.length} period{data.maintenance.length === 1 ? "" : "s"} left
                    out
                  </td>
                </tr>
              )}
              {data.outages?.map((o) => (
                <tr key={`${o.start} ${o.reason}`}>
                  <th scope="row">Planned outage</th>
                  <td>
                    {o.reason}, {formatDateTime(new Date(o.start))} to{" "}
                    {formatDateTime(new Date(o.end))}
                  </td>
                  <td className="num">Left out</td>
                </tr>
              ))}
              <tr>
                <th scope="row">Data quality and coverage</th>
                <td>Bad, stale or flatline; under 70 % of sensors usable</td>
                <td className="num">{share(data.quality_removed, data.cycles)} removed</td>
              </tr>
              <tr>
                <th scope="row">Operating mode</th>
                <td>{applied.modeFilters.length ? applied.modeFilters.join(" and ") : "None"}</td>
                <td className="num">{share(data.mode_removed, data.cycles)} removed</td>
              </tr>
              <tr>
                <th scope="row">Outliers</th>
                <td>Over 4 robust standard deviations from the median</td>
                <td className="num">{share(data.outlier_removed, data.cycles)} removed</td>
              </tr>
              <tr>
                <th scope="row">Multivariate outliers</th>
                <td>Beyond 99.9 % of every operating cluster</td>
                <td className="num">{share(data.multivariate_removed, data.cycles)} removed</td>
              </tr>
              <tr>
                <th scope="row">Excluded on the trend</th>
                <td>
                  {exclusions.length
                    ? `${exclusions.length} period${exclusions.length === 1 ? "" : "s"}`
                    : "None"}
                </td>
                <td className="num">{share(data.excluded_removed, data.cycles)} removed</td>
              </tr>
            </tbody>
          </table>
          <fieldset className="builder-filters">
            <legend>Excluded periods</legend>
            {exclusions.map((p, i) => (
              <div key={i} className="builder-row">
                <PeriodFields
                  label={`Excluded period ${i + 1}`}
                  value={p}
                  onChange={(value) =>
                    setExclusions(exclusions.map((q, j) => (j === i ? value : q)))
                  }
                />
                <button
                  type="button"
                  className="btn btn-s btn-sm"
                  onClick={() => setExclusions(exclusions.filter((_, j) => j !== i))}
                >
                  Remove excluded period {i + 1}
                </button>
              </div>
            ))}
            <button
              type="button"
              className="btn btn-s btn-sm"
              onClick={() => {
                const first = draft.training[0];
                if (!first) return;
                const start = fromLocalInput(first.start).getTime();
                exclude(start, start + 3_600_000);
              }}
            >
              Add an excluded period
            </button>
          </fieldset>
          <table className="tb">
            <caption>Training data summary</caption>
            <tbody>
              <tr>
                <th scope="row">Periods</th>
                <td>
                  {draft.training
                    .map(
                      (p) =>
                        `${formatDateTime(fromLocalInput(p.start))} to ${formatDateTime(fromLocalInput(p.end))}`,
                    )
                    .join("; ")}
                </td>
              </tr>
              <tr>
                <th scope="row">Cycles ({data.cycle_s} s)</th>
                <td>{data.cycles.toLocaleString("en-GB")}</td>
              </tr>
              <tr>
                <th scope="row">Retained</th>
                <td>
                  {share(data.retained, data.cycles)} ({data.retained.toLocaleString("en-GB")};{" "}
                  {removed.toLocaleString("en-GB")} removed)
                </td>
              </tr>
              <tr>
                <th scope="row">Sensors</th>
                <td>
                  {data.sensors.length}
                  {flagged.length > 0 && (
                    <>
                      {" "}
                      ({flagged.length} flagged:{" "}
                      {flagged
                        .map((s) => `${s.source_name} usable ${share(s.usable_share, 1)}`)
                        .join(", ")}
                      )
                    </>
                  )}
                </td>
              </tr>
              <tr>
                <th scope="row">Operating clusters</th>
                <td>
                  {clusters.text}
                  {clusters.small.length > 0 && (
                    <div className="form-warning">
                      Cluster{clusters.small.length === 1 ? "" : "s"} {clusters.small.join(", ")}{" "}
                      hold
                      {clusters.small.length === 1 ? "s" : ""} under 5 % of the data and may be
                      learnt poorly. Extend the training period.
                    </div>
                  )}
                </td>
              </tr>
              <tr>
                <th scope="row">Minimum data</th>
                <td>
                  {data.blocked ? (
                    <span className="err">{data.blocked}</span>
                  ) : (
                    "Passes (2,000 cycles and 50 % of the period)"
                  )}
                </td>
              </tr>
            </tbody>
          </table>
        </>
      )}
      <label className="chk" style={{ marginTop: 12 }}>
        <input
          type="checkbox"
          checked={!!draft.healthyConfirmed}
          onChange={(e) => setDraft({ ...draft, healthyConfirmed: e.target.checked })}
        />
        <span>
          The equipment was healthy in the training periods. A fault present then would never be
          detected.
        </span>
      </label>
      <StepFooter
        step={3}
        problems={problems}
        go={go}
        next={() => train.mutate()}
        nextLabel="Train model"
        busy={train.isPending}
        error={train.error}
      />
    </Step>
  );
}

// ------------------------------------------------------------------ 4 train and validate

function metric(metrics: Record<string, unknown> | null | undefined, key: string): number {
  return Number(metrics?.[key] ?? 0);
}

export function StepTrain({ draft, setDraft, model, go, saved }: StepProps) {
  const client = useQueryClient();
  const latest = model?.versions[model.versions.length - 1];
  const running = latest?.status === "Training";
  const job = useQuery({
    queryKey: ["jobs", draft.jobId],
    queryFn: ({ signal }) => fetchJob(draft.jobId!, signal),
    enabled: draft.jobId !== null && running,
    // The live stream refreshes it at once; polling covers a stream that is down.
    refetchInterval: (q) =>
      q.state.data && ["succeeded", "failed"].includes(q.state.data.status) ? false : 3000,
  });
  const retrain = useMutation({
    mutationFn: async () => {
      const savedModel = await saveModel(toDefinition(draft, !inService(model)));
      const started = await startTraining(savedModel.id, !!draft.healthyConfirmed);
      return { savedModel, jobId: started.job_id };
    },
    onSuccess: ({ savedModel, jobId }) => {
      void client.invalidateQueries({ queryKey: ["models"] });
      saved(savedModel, { ...draft, jobId }, 4);
    },
  });
  if (!latest) return null;
  const metrics = latest.metrics;
  const report = validationReport(metrics);
  const percent = job.data?.progress ?? null;

  return (
    <Step title="Train and validate">
      <p>
        Version {latest.version} <strong>{latest.status}</strong>
      </p>
      {latest.status === "Draft" && (
        <p>
          The draft is saved but not training.{" "}
          <button type="button" className="btn btn-s btn-sm" onClick={() => retrain.mutate()}>
            Start training
          </button>
        </p>
      )}
      {running && (
        <div className="builder-progress">
          <label className="fld">
            <span>
              Training{percent !== null ? `: ${Math.round(percent)} %` : "…"}
              {job.data?.status === "queued" ? " (waiting for the worker)" : ""}
            </span>
            <progress max={100} value={percent ?? undefined} />
          </label>
          <p className="sec s13">Training runs in the background. You can leave this page.</p>
        </div>
      )}
      {latest.status === "Failed" && (
        <div role="alert">
          <p className="err">Training failed: {latest.error}</p>
          <p>
            Change the definition in the earlier steps, or{" "}
            <button
              type="button"
              className="btn btn-s btn-sm"
              disabled={retrain.isPending}
              onClick={() => retrain.mutate()}
            >
              train again
            </button>
          </p>
        </div>
      )}
      {latest.status === "Validated" && (
        <>
          <KeyValues
            cols={2}
            rows={[
              [
                "Training cycles kept",
                `${metric(metrics, "training_retained").toLocaleString("en-GB")} of ${metric(metrics, "training_cycles").toLocaleString("en-GB")} (${share(metric(metrics, "training_retained"), metric(metrics, "training_cycles"))})`,
              ],
              [
                "Validation cycles kept",
                `${metric(metrics, "validation_retained").toLocaleString("en-GB")} of ${metric(metrics, "validation_cycles").toLocaleString("en-GB")}`,
              ],
              [
                "Sensors at their scale floor",
                ((metrics?.floored_sensors as string[] | undefined) ?? []).join(", ") || "None",
              ],
              [
                "Details",
                <Link key="v" to={`/models/${model.id}/versions/${latest.version}`}>
                  Version {latest.version} in full
                </Link>,
              ],
            ]}
          />
          {report && <h3 className="pt">Validation report</h3>}
          {report && <ValidationReportTable report={report} />}
        </>
      )}
      {retrain.error !== null && (
        <ul role="alert" className="err">
          {problemsOf(retrain.error).map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <StepFooter
        step={4}
        problems={latest.status === "Validated" ? [] : ["Wait until the version is Validated"]}
        go={go}
        next={() => {
          setDraft(withProposedLimits({ ...draft, jobId: null }, latest.id, report));
          go(5);
        }}
      />
    </Step>
  );
}

// ------------------------------------------------------------------ 5 alert limits

/** How the Deviation Index was spread over the validation period, against the limits. */
function DiHistogram({
  histogram,
  warning,
  alert,
  perWeek,
}: {
  histogram: { top: number; counts: number[] } | null;
  warning: number;
  alert: number;
  perWeek: number | null;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const counts = histogram?.counts ?? [];
  const total = counts.reduce((n, c) => n + c, 0);
  const top = histogram?.top ?? Math.max(alert * 1.3, 10);
  const bins = Math.max(1, counts.length);
  const peak = Math.max(1, ...counts);
  const L = 20;
  const W = 390;
  const base = 190;
  const axis = Math.max(top, alert * 1.15, warning * 1.15);
  const x = (v: number) => L + (Math.min(v, axis) / axis) * (W - L);
  const bw = (x(top) - L) / bins;
  const width = top / bins;
  const label = (v: number) =>
    x(v) > W - 40
      ? { x: x(v) - 4, anchor: "end" as const }
      : { x: x(v) + 4, anchor: "start" as const };
  const share = (n: number) =>
    total ? `${((100 * n) / total).toLocaleString("en-GB", { maximumFractionDigits: 1 })} %` : "—";
  const zoneOf = (v: number) => (v >= alert ? "Alert" : v >= warning ? "Watch" : "Healthy");
  const step = axis > 60 ? 20 : axis > 30 ? 10 : 5;
  const xTicks: number[] = [];
  for (let v = 0; v <= axis; v += step) xTicks.push(v);
  const binText = (i: number) =>
    i === bins - 1
      ? `${(i * width).toFixed(1)} % and above`
      : `${(i * width).toFixed(1)} to ${((i + 1) * width).toFixed(1)} %`;
  const above = (i: number) => counts.slice(i).reduce((n, c) => n + c, 0);
  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * 400;
    const i = Math.floor((px - L) / bw);
    setHover(i >= 0 && i < bins ? i : null);
  };
  return (
    <section className="pnl" aria-label="Deviation on the validation period">
      <div className="pnlh">
        <span className="pt">Deviation on the validation period</span>
        {perWeek !== null && (
          <span className={`pill${perWeek > 1 ? " p-warning" : ""}`}>
            <span className="d" />
            {perWeek.toLocaleString("en-GB")} false alerts a week (proposed limits)
          </span>
        )}
      </div>
      {!histogram ? (
        <p className="sec s13">Retrain this version to see the distribution.</p>
      ) : (
        <div className="ichart">
          <div className="ichart-head">
            <span className="ichart-title">Validation cycles by Deviation Index</span>
            <div className="ichart-tools">
              <button
                type="button"
                className="ichart-btn ichart-text"
                aria-expanded={table}
                onClick={() => setTable(!table)}
              >
                {table ? "Hide data" : "View data"}
              </button>
            </div>
          </div>
          <svg
            className="chart"
            viewBox="0 0 400 230"
            role="img"
            aria-label="Distribution of the Deviation Index with the warning and alert limits"
            onPointerMove={onMove}
            onPointerLeave={() => setHover(null)}
          >
            <rect
              className="zone zone-neutral"
              x={L}
              y={10}
              width={x(warning) - L}
              height={base - 10}
            />
            <rect
              className="zone zone-warning"
              x={x(warning)}
              y={10}
              width={x(alert) - x(warning)}
              height={base - 10}
            />
            <rect
              className="zone zone-danger"
              x={x(alert)}
              y={10}
              width={W - x(alert)}
              height={base - 10}
            />
            {counts.map((c, i) => (
              <rect
                key={i}
                x={L + i * bw + 1}
                y={base - (c / peak) * 170}
                width={bw - 2}
                height={(c / peak) * 170}
                style={{
                  fill: "var(--traverse-chart-series-1)",
                  opacity: hover === null || hover === i ? 0.85 : 0.45,
                }}
              />
            ))}
            <line
              x1={L}
              x2={W}
              y1={base}
              y2={base}
              style={{ stroke: "var(--traverse-border-strong)" }}
            />
            <line className="lw" x1={x(warning)} x2={x(warning)} y1={10} y2={base} />
            <text
              x={label(warning).x}
              textAnchor={label(warning).anchor}
              y={22}
              className="tw"
              style={{ fontSize: 11 }}
            >
              Warning {warning}
            </text>
            <line className="la" x1={x(alert)} x2={x(alert)} y1={10} y2={base} />
            <text
              x={label(alert).x}
              textAnchor={label(alert).anchor}
              y={40}
              className="ta"
              style={{ fontSize: 11 }}
            >
              Alert {alert}
            </text>
            {xTicks.map((v) => (
              <text key={v} x={x(v)} y={208} textAnchor="middle" style={{ fontSize: 11 }}>
                {v} %
              </text>
            ))}
          </svg>
          {hover !== null && (
            <div
              className={`ichart-tip${(x((hover + 0.5) * width) / 400) * 100 > 60 ? " left" : ""}`}
              style={{ left: `${(x((hover + 0.5) * width) / 400) * 100}%` }}
              aria-hidden="true"
            >
              <div className="ichart-tip-t">DI {binText(hover)}</div>
              <div className="ichart-tip-r">
                <span>Cycles</span>
                <b>{counts[hover]!.toLocaleString("en-GB")}</b>
              </div>
              <div className="ichart-tip-r">
                <span>Share of validation</span>
                <b>{share(counts[hover]!)}</b>
              </div>
              <div
                className={`ichart-tip-z z-${{ Healthy: "neutral", Watch: "warning", Alert: "danger" }[zoneOf(hover * width)]}`}
              >
                {zoneOf(hover * width)}
              </div>
              <div className="ichart-tip-m">
                {share(above(hover))} of cycles at or above {(hover * width).toFixed(1)} %
              </div>
            </div>
          )}
          {table && (
            <div className="tw" style={{ maxHeight: 260, overflow: "auto", marginTop: 8 }}>
              <table className="tb">
                <caption className="cap">Validation cycles by Deviation Index</caption>
                <thead>
                  <tr>
                    <th scope="col">Deviation Index</th>
                    <th scope="col" className="num">
                      Cycles
                    </th>
                    <th scope="col" className="num">
                      Share
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {counts.map((c, i) => (
                    <tr key={i}>
                      <td>{binText(i)}</td>
                      <td className="num">{c.toLocaleString("en-GB")}</td>
                      <td className="num">{share(c)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
      <p className="s13" style={{ marginTop: 8 }}>
        {total.toLocaleString()} validation cycles
      </p>
    </section>
  );
}

export function StepLimits({ draft, setDraft, model, go }: StepProps) {
  const client = useQueryClient();
  const live = inService(model);
  const save = useMutation({
    mutationFn: () => saveAlertRules(model!.id, alertRules(draft)),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["models"] });
      go(6);
    },
  });
  const di = draft.di;
  const validated = model?.versions.findLast((v) => v.status === "Validated");
  const report = validationReport(validated?.metrics);
  // Start from the version's proposed limits when they have not been applied yet (the
  // engineer left while it trained); limits already set are kept.
  const proposed = validated ? withProposedLimits(draft, validated.id, report) : draft;
  useEffect(() => {
    if (proposed !== draft) setDraft(proposed);
  }, [proposed, draft, setDraft]);

  return (
    <>
      <div className="two">
        <Step title="Alert limits">
          <div className="pnlh">
            <span className="pt">Deviation Index</span>
            {report && (
              <span className="meta">
                {di.warning === report.proposed.di_warning && di.alert === report.proposed.di_alert
                  ? "As proposed"
                  : "Changed from the proposal"}
              </span>
            )}
            <HowTo title="Proposed limits" label="About the proposed limits">
              {report
                ? `Proposed from the validation period: warning ${report.proposed.di_warning} % (1.2 × P99), alert ${report.proposed.di_alert} % (1.5 × P99.9, at least 10 %), sensor |z| 3 and 5.`
                : "Defaults: warning 15 %, alert 25 %, sensor |z| 3 and 5."}
              {live && ` Version ${live.version} keeps its limits until this one is deployed.`}
            </HowTo>
          </div>
          {report && di.warning < report.proposed.di_warning && (
            <p className="form-warning" role="status">
              Below the proposed {report.proposed.di_warning} %: expect more false alerts.
            </p>
          )}
          <LimitFields draft={draft} setDraft={setDraft} />
        </Step>
        {model && validated && (
          <div className="col">
            <FalseAlertPanel
              versionId={validated.id}
              rules={alertRules(draft)}
              onApply={(suggested) => setDraft(withRules(draft, suggested))}
            />
            <DiHistogram
              histogram={report?.histogram ?? null}
              warning={di.warning}
              alert={di.alert}
              perWeek={null}
            />
          </div>
        )}
      </div>
      <StepFooter
        step={5}
        problems={stepProblems(5, draft)}
        go={go}
        next={() => (live ? go(6) : save.mutate())}
        busy={save.isPending}
        error={save.error}
      />
    </>
  );
}

// ------------------------------------------------------------------ 6 deploy

export function StepDeploy({ draft, model, go, done }: StepProps) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const [confirming, setConfirming] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const latest = model?.versions[model.versions.length - 1];
  const live = inService(model);
  if (!model || !latest) return null;
  const metrics = latest.metrics;

  const approval = model.approval_required ? (latest.approval ?? null) : null;
  const asked = approval !== null && sameLimits(approval.rules, alertRules(draft));
  const mayDeploy = !model.approval_required || (asked && approval?.approved_at != null);

  async function request(note: string) {
    await requestApproval(latest!.id, alertRules(draft), note);
    announce(`Approval of ${model!.asset_code} / ${model!.name} version ${latest!.version} asked`);
    await client.invalidateQueries({ queryKey: ["models"] });
  }

  async function deploy() {
    // The approved limits are set by the deployment itself.
    if (live && !model!.approval_required) await saveAlertRules(model!.id, alertRules(draft));
    await changeVersion(latest!.id, "deploy");
    announce(`${model!.asset_code} / ${model!.name} version ${latest!.version} deployed`);
    await client.invalidateQueries({
      predicate: (q) =>
        ["models", "assets", "fleet", "alerts", "scores"].includes(String(q.queryKey[0])),
    });
    done(latest!.version);
  }

  const rules = alertRules(draft);
  return (
    <Step title="Deploy">
      <KeyValues
        cols={2}
        rows={[
          ["Status", latest.status],
          ["In service now", live ? `Version ${live.version} (${live.status})` : "None"],
          [
            "Sensors",
            `${draft.sensors.length} (${draft.sensors.filter((s) => s.required).length} required)`,
          ],
          [
            "Training cycles kept",
            share(metric(metrics, "training_retained"), metric(metrics, "training_cycles")),
          ],
          ["Operating mode", draft.modeFilters.join(" and ") || "Always"],
          ["Settling time after a start", draft.settleMin ? `${draft.settleMin} min` : "None"],
          ["Duty sensors", dutySensors(draft).join(", ") || "None"],
          [
            "Deviation Index limits",
            `Warning ${rules.di.warning} %, alert ${rules.di.alert} %, ${rules.di.persistence_n} of ${rules.di.persistence_m} cycles`,
          ],
          [
            "Sensor |z| rules",
            rules.sensors.length
              ? rules.sensors.map((r) => `${r.tag} ${r.warning} and ${r.alert}`).join(", ")
              : "None",
          ],
          [
            "Shadow operation",
            latest.status === "Validated" ? <ShadowSummary key="s" version={latest} /> : "—",
          ],
        ]}
      />
      {latest.status !== "Validated" ? (
        <p role="alert">Only a Validated version can be deployed; this one is {latest.status}.</p>
      ) : (
        <div className="builder-buttons" style={{ marginTop: 16 }}>
          <button type="button" className="btn btn-s" onClick={() => go(5)}>
            Back
          </button>
          {mayDeploy ? (
            <button type="button" className="btn btn-p" onClick={() => setConfirming(true)}>
              Deploy version {latest.version}
            </button>
          ) : (
            !asked && (
              <button type="button" className="btn btn-p" onClick={() => setRequesting(true)}>
                Request approval
              </button>
            )
          )}
        </div>
      )}
      {latest.status === "Validated" && model.approval_required && (
        <p className="s13" role="status">
          {approval === null
            ? "A second model engineer must approve before deployment."
            : !asked
              ? `The limits differ from those ${approval.approved_at ? "approved" : "submitted for approval"}. Send a new request.`
              : approval.approved_at
                ? `Approved by ${approval.approved_by ?? "a second engineer"} on ${formatDateTime(new Date(approval.approved_at))}.`
                : `Awaiting approval since ${formatDateTime(new Date(approval.requested_at))}.`}{" "}
          {approval !== null && (
            <Link to={`/models/${model.id}/versions/${latest.version}`}>Open the request</Link>
          )}
        </p>
      )}
      <ConfirmDialog
        open={requesting}
        onOpenChange={setRequesting}
        title={`Request approval of ${model.asset_code} / ${model.name} version ${latest.version}?`}
        consequence="A second model engineer reviews the version and these limits."
        confirmLabel="Request approval"
        reasonLabel="Note for the approver"
        reasonOptional
        onConfirm={request}
      />
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Deploy ${model.asset_code} / ${model.name} version ${latest.version}?`}
        consequence={
          live
            ? `Version ${latest.version} replaces version ${live.version} from the next cycle. Open alerts carry on.`
            : `Version ${latest.version} scores and raises alerts from the next cycle.`
        }
        confirmLabel="Deploy"
        onConfirm={deploy}
      />
    </Step>
  );
}
