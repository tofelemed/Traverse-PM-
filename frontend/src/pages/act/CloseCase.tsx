import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { fetchPlantCurrency } from "../../api/admin";
import { fetchAsset } from "../../api/assets";
import { type CaseDetail, type Outcome, closeCase, fetchWorkEffect } from "../../api/cases";
import { errorMessages } from "../../api/client";
import { fetchLibrary } from "../../api/diagnostics";
import { fromZoneInput, toZoneInput } from "../../app/format";
import { NUMBER_HINT, readNumber } from "../../app/numbers";
import { timeZoneLabel } from "../../app/timeRange";
import { OUTCOME_LABEL, runningHours, shortTag } from "../../app/words";
import { Dialog, Problems } from "../../components/ui";

/** What a closed case asks of the model engineers, where the outcome alone decides it. */
const ASKS: Partial<Record<Outcome, string>> = {
  false_alert: "The model engineers will be asked to review the alert limits.",
  known_condition: "The model engineers will be asked to train on this condition.",
  sensor_issue: "The model engineers will be asked to tune the data-quality rules.",
};
const BASIS = [
  "Avoided unplanned downtime",
  "Avoided secondary damage",
  "Planned instead of emergency repair",
];
const OTHER = "other";

/** UC-13: the outcome of a case, and for a true finding what was found and what it was worth. */
export function CloseDialog({
  c,
  onClose,
  onDone,
}: {
  c: CaseDetail;
  onClose: () => void;
  onDone: (c: CaseDetail) => void;
}) {
  const client = useQueryClient();
  const asset = useQuery({
    queryKey: ["assets", c.asset_id],
    queryFn: ({ signal }) => fetchAsset(c.asset_id, signal),
  });
  const modes = useQuery({
    queryKey: ["library", asset.data?.asset_type ?? null],
    queryFn: ({ signal }) => fetchLibrary(asset.data?.asset_type ?? null, false, signal),
    enabled: asset.isSuccess,
  });
  const currency = useQuery({
    queryKey: ["plant", "currency"],
    queryFn: ({ signal }) => fetchPlantCurrency(signal),
  });
  // A case without alerts reports a failure: nothing else can come of it.
  const reported = c.alert_ids.length === 0;
  const [outcome, setOutcome] = useState<Outcome | "">(reported ? "true_finding" : "");
  const [mode, setMode] = useState("");
  const [other, setOther] = useState("");
  const [baseline, setBaseline] = useState(false);
  const [avoided, setAvoided] = useState(false);
  const [value, setValue] = useState("");
  const [basis, setBasis] = useState(BASIS[0]!);
  const [lessons, setLessons] = useState("");
  const [dcsAlarm, setDcsAlarm] = useState("");
  const failedAt = c.functional_failure_at
    ? toZoneInput(new Date(c.functional_failure_at)).slice(0, 16)
    : "";
  const [failure, setFailure] = useState(failedAt);
  const sensors = [
    ...new Map(
      c.snapshot.models
        .flatMap((m) => m.sensors ?? [])
        .map(
          (s) => [s.tag_id, s.source_name ? shortTag(s.source_name) : `Tag ${s.tag_id}`] as const,
        ),
    ),
  ];
  const [sensor, setSensor] = useState("");
  const [tried, setTried] = useState(false);

  const finding = outcome === "true_finding";
  const named = mode === OTHER ? other.trim() !== "" : mode !== "";
  // An avoided event needs work that was done, and no failure.
  const mayAvoid = finding && !failure && c.actions.some((a) => a.status === "done");
  const amount = readNumber(value);
  const unclear = finding && value.trim() !== "" && (amount === null || amount < 0);
  const close = useMutation({
    mutationFn: () =>
      closeCase(c.id, {
        outcome: outcome as Outcome,
        confirmed_mode_id: finding && mode !== OTHER ? Number(mode) : null,
        mode_other: finding && mode === OTHER ? other.trim() : null,
        baseline_changed: finding && baseline,
        avoided: mayAvoid && avoided,
        sensor_ids: outcome === "sensor_issue" && sensor ? [Number(sensor)] : [],
        dcs_alarm_at: finding && dcsAlarm ? fromZoneInput(dcsAlarm).toISOString() : null,
        functional_failure_at: !finding || !failure ? null : timeOf(failure),
        value_estimate: finding ? amount : null,
        value_basis: finding && amount !== null ? basis : null,
        lessons: lessons.trim() || null,
      }),
    onSuccess: (updated) => {
      onDone(updated);
      // A true finding is kept as maintenance too, and may ask for a retrain.
      for (const key of ["cases", "alerts", "reports", "maintenance", "models", "model-reviews"])
        void client.invalidateQueries({ queryKey: [key] });
      onClose();
    },
  });
  /** The time as it was reported, to the second, unless it was changed here. */
  const timeOf = (text: string) =>
    text === failedAt ? c.functional_failure_at : fromZoneInput(text).toISOString();
  const valid = outcome !== "" && (!finding || named) && !unclear;
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Close case ${c.number}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={close.isPending}
            onClick={() => {
              setTried(true);
              if (valid) close.mutate();
            }}
          >
            Close case
          </button>
        </>
      }
    >
      <TooEarly c={c} />
      <div className="fld">
        <label htmlFor="cl-o">Outcome (required)</label>
        <select
          id="cl-o"
          className="sl"
          value={outcome}
          disabled={reported}
          onChange={(e) => setOutcome(e.target.value as Outcome | "")}
        >
          <option value="">Select an outcome</option>
          {Object.entries(OUTCOME_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        {tried && !outcome && <span className="err">Select an outcome.</span>}
      </div>
      {finding && (
        <>
          <div className="fld">
            <label htmlFor="cl-m">Confirmed failure mode (required)</label>
            <select id="cl-m" className="sl" value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="">Select a failure mode</option>
              {(modes.data ?? []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
              <option value={OTHER}>Not in the list</option>
            </select>
            {tried && !mode && <span className="err">Select what was found.</span>}
          </div>
          {mode === OTHER && (
            <div className="fld">
              <label htmlFor="cl-mo">What was found (required)</label>
              <input
                id="cl-mo"
                className="in"
                maxLength={200}
                value={other}
                onChange={(e) => setOther(e.target.value)}
              />
              {tried && !named ? (
                <span className="err">Describe what was found.</span>
              ) : (
                <span className="meta">The model engineers will be asked to add it.</span>
              )}
            </div>
          )}
          <label className="chk">
            <input
              type="checkbox"
              checked={baseline}
              onChange={(e) => setBaseline(e.target.checked)}
            />
            <span>A part was replaced or the machine realigned: ask for a retrain</span>
          </label>
          <div className="fg">
            <div className="fld">
              <label htmlFor="cl-dcs">DCS alarm came at (if it did)</label>
              <input
                id="cl-dcs"
                className="in"
                type="datetime-local"
                value={dcsAlarm}
                onChange={(e) => setDcsAlarm(e.target.value)}
              />
            </div>
            <div className="fld">
              <label htmlFor="cl-ff">Functional failure at (if it failed)</label>
              <input
                id="cl-ff"
                className="in"
                type="datetime-local"
                value={failure}
                onChange={(e) => setFailure(e.target.value)}
              />
            </div>
          </div>
          <p className="meta" style={{ margin: "-4px 0 8px" }}>
            Times are in {timeZoneLabel()} and may be before the alert.
          </p>
          {mayAvoid && (
            <label className="chk">
              <input
                type="checkbox"
                checked={avoided}
                onChange={(e) => setAvoided(e.target.checked)}
              />
              <span>The work avoided a failure</span>
            </label>
          )}
          <div className="fg">
            <div className="fld">
              <label htmlFor="cl-v">
                Estimated value{currency.data ? `, ${currency.data}` : ""}
              </label>
              <input
                id="cl-v"
                className="in"
                inputMode="decimal"
                placeholder="For example 42000"
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
              {unclear ? (
                <span className="err">
                  {amount === null ? NUMBER_HINT : "The value cannot be below 0."}
                </span>
              ) : (
                amount !== null && (
                  <span className="meta">Stored as {amount.toLocaleString("en-GB")}</span>
                )
              )}
            </div>
            <div className="fld">
              <label htmlFor="cl-b">Basis of the estimate</label>
              <select
                id="cl-b"
                className="sl"
                value={basis}
                disabled={!value.trim()}
                onChange={(e) => setBasis(e.target.value)}
              >
                {BASIS.map((b) => (
                  <option key={b}>{b}</option>
                ))}
              </select>
            </div>
          </div>
        </>
      )}
      {outcome === "sensor_issue" && sensors.length > 0 && (
        <div className="fld">
          <label htmlFor="cl-s">Sensor</label>
          <select
            id="cl-s"
            className="sl"
            value={sensor}
            onChange={(e) => setSensor(e.target.value)}
          >
            <option value="">The sensor of the alert</option>
            {sensors.map(([tagId, name]) => (
              <option key={tagId} value={tagId}>
                {name}
              </option>
            ))}
          </select>
        </div>
      )}
      <div className="fld">
        <label htmlFor="cl-l">Lessons learned</label>
        <textarea
          id="cl-l"
          className="ta"
          placeholder="What did the data show, and how early?"
          value={lessons}
          onChange={(e) => setLessons(e.target.value)}
        />
      </div>
      {outcome && ASKS[outcome] && <div className="notice">{ASKS[outcome]}</div>}
      <Problems messages={close.isError ? errorMessages(close.error) : []} />
    </Dialog>
  );
}

/** What speaks against closing now; the person decides. */
function TooEarly({ c }: { c: CaseDetail }) {
  const effect = useQuery({
    queryKey: ["cases", c.id, "effect"],
    queryFn: ({ signal }) => fetchWorkEffect(c.id, signal),
  }).data;
  if (!effect) return null;
  const active = effect.active_alerts.map((a) => `A-${a}`);
  const hours = Math.min(...effect.models.map((m) => m.running_h));
  const short = effect.last_done !== null && hours < effect.watch_h;
  if (!active.length && !short) return null;
  return (
    <p className="notice warn" role="status">
      {active.length > 0 &&
        `${active.join(", ")} ${active.length === 1 ? "is" : "are"} still active. `}
      {short &&
        `${hours < 1 ? "Less than 1 running hour" : `Only ${runningHours(hours)}`} since the last action; ${effect.watch_h} show whether the work held.`}
    </p>
  );
}
