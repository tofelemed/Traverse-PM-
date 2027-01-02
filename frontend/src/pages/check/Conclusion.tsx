import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { CaseSummary } from "../../api/cases";
import { fetchDiagnosis } from "../../api/diagnostics";
import type { Forecast } from "../../api/forecasts";
import type { Alert, ModelDetail, ModelSummary, ZonedTag } from "../../api/types";
import { type Deadline, deadlineOf } from "../../app/actBy";
import { useRoleName } from "../../app/data";
import { formatDateTime } from "../../app/format";
import { useCan } from "../../app/permissions";
import {
  alertState,
  alertText,
  causeName,
  settlingText,
  shortTag,
  upperFirst,
} from "../../app/words";
import type { Band } from "../../components/status";
import { BandPill } from "../../components/ui";
import { ActBy } from "../../components/ActBy";
import { known } from "../../components/readState";
import { needsAck } from "../alerts/alertsModel";
import { forecastLine, oldForecast } from "../diagnostics/forecastModel";

function Answer({
  label,
  value,
  children,
}: {
  label: string;
  value: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div>
      <h3 className="cap">{label}</h3>
      <div className="ans">{value}</div>
      {children}
    </div>
  );
}

const NOT_ASSESSED = {
  blind: "Cannot be assessed",
  settling: "Not assessed while settling",
  stopped: "Not assessed while stopped",
};

/** A diagnosis made this much before the alert is about something else, such as the time
 * before a stop when the alert came during the start that followed. */
const SAME_EVENT_MS = 3_600_000;

/** The reading in the worst vibration zone. Zones are compared from their lower end: "B/C"
 * is at least B. */
function worstZone(readings: readonly ZonedTag[]): ZonedTag | undefined {
  return readings
    .filter((s) => s.zone)
    .sort((a, b) => b.zone!.charCodeAt(0) - a.zone!.charCodeAt(0))[0];
}

/** Keeps a number on the same line as its unit. */
const together = (text: string) => text.replace(/(\d) (d|h)\b/g, "$1\u00a0$2");

/**
 * What the person who opens the equipment needs first: its state, the likely cause, the time
 * left and what to do (ISO 13374 state detection, health assessment, prognosis, advisory).
 * The evidence is on the tabs below, which are the way to it.
 */
export function Conclusion({
  model,
  inPreparation,
  health,
  band,
  alert,
  others,
  alertsUrl,
  closedAlert,
  stoppedAt,
  openCase,
  otherCase,
  forecast,
  forecastUnit,
  limitAlert,
  limitCase,
  vibration = [],
  facts,
  picker,
  loading,
}: {
  model: ModelDetail | undefined;
  /** Of an equipment without a model in service: the one that is being made. */
  inPreparation?: ModelSummary;
  /** The model is still being read: nothing can be said yet, not even that there is none. */
  loading: boolean;
  health: number | null;
  band: Band | null;
  alert: Alert | undefined;
  /** How many more alerts of this equipment are open, and where they are listed. */
  others: number;
  alertsUrl: string;
  /** The alert a link named, when it is no longer open. */
  closedAlert?: Alert;
  /** When the equipment stopped, if it is not running. */
  stoppedAt?: string | null;
  /** The open case of the alert; of the equipment while it has no alert. */
  openCase: CaseSummary | undefined;
  /** An open case of the equipment that does not hold the alert. */
  otherCase?: CaseSummary;
  forecast: Forecast | undefined;
  forecastUnit?: string | null;
  /** The alert the forecast belongs to, when it is not the one shown: its limit comes first. */
  limitAlert?: Alert;
  /** The open case of that alert. */
  limitCase?: CaseSummary;
  /** The readings now; those with vibration zones are named with the worst zone. */
  vibration?: readonly ZonedTag[];
  facts: ReactNode;
  picker?: ReactNode;
}) {
  const may = useCan();
  // Without a score nothing may be said about cause or time (NE 107: no false "good").
  const blind = !model?.in_service || band === "Unknown" || band === null;
  const deviates = !!alert || band === "Alert" || band === "Watch";
  // An alert waits while its equipment is out as planned: no time runs towards a limit then.
  const held = !!alert?.held_until;
  const stopped = band === "Not running" && (!alert || held);
  const settlingUntil = model?.runtime?.settling_until;
  // A limit beside the model speaks while the model does not: its cause is not known.
  const unscored = health === null && (band === "Alert" || band === "Watch");
  const why = stopped ? "stopped" : settlingUntil ? "settling" : blind || unscored ? "blind" : null;
  // Of an alert that returned to normal or waits, the cause is in the readings of its own moment.
  const returned = !!alert && !alert.condition_active;
  const past = returned || held;
  const at = past ? alert.raised_at : null;
  const diagnosed = !!model && deviates && (past || (!settlingUntil && !unscored));
  const diagnosis = useQuery({
    queryKey: ["models", model?.id, "diagnosis", at ?? "latest"],
    queryFn: ({ signal }) => fetchDiagnosis(model!.id, at, signal),
    enabled: diagnosed,
  });
  const found = diagnosis.data;
  const stale = at && found?.at && Date.parse(at) - Date.parse(found.at) > SAME_EVENT_MS;
  const seen = diagnosed && !stale ? found : undefined;
  const cause = seen?.cause;
  const roleName = useRoleName(!!cause && !cause.confirmed);
  const largest = seen?.largest;
  const repair = seen?.modes.find((m) => m.mode.id === cause?.mode_id)?.mode;
  const tasks = repair?.tasks ?? [];
  const todo = () => {
    if (inPreparation) return `Model v${inPreparation.latest.version} is not yet in service`;
    if (!model) return may("models") ? "Build a model" : "Ask a model engineer for a model";
    if (returned && needsAck(alert))
      return may("alert_actions") ? "Acknowledge the returned alert" : "Awaits acknowledgement";
    if (held) return "Check it during the outage";
    if (cause && !returned)
      return may("manage_cases") ? "Check, then open a case" : "Check it on site, add what you see";
    if (blind && !settlingUntil) return "Restore the readings the model needs";
    return deviates && !returned ? "Check the readings" : "Nothing needed";
  };
  // Nor while it stands for another reason, or has just started.
  const standing = band === "Not running";
  const ahead = held || standing || settlingUntil ? undefined : forecast;
  const old = ahead?.valid && oldForecast(ahead.at);
  const unknown = standing ? "stopped" : why;
  const timedBy = limitAlert ? limitCase : openCase;
  const deadline: Deadline = timedBy ?? deadlineOf(ahead, repair?.lead_days);
  const inHand = openCase && `${openCase.number}, ${openCase.status.toLowerCase()}`;
  const waiting = loading || (diagnosed && diagnosis.isPending);
  const limit = alert?.condition_active
    ? alert.conditions?.find((c) => c.source !== "model")
    : undefined;
  const zone = band === "Not running" ? undefined : worstZone(vibration);
  return (
    <section className="pnl" aria-label="Conclusion">
      {picker}
      <div className="concl">
        <Answer
          label="State"
          value={
            <span
              style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "0 12px" }}
            >
              {band !== "Not running" && (
                <span className="bigh">{health === null ? "n/a" : Math.round(health)}</span>
              )}
              <BandPill band={band} settlingUntil={settlingUntil} />
            </span>
          }
        >
          {alert && (
            <p className="s13">
              {alert.severity === "Warning" ? (
                <>
                  <Link to={`/alerts?severity=Warning&alert=${alert.id}`}>
                    Warning A-{alert.id}
                  </Link>
                  , closes by itself, raised{" "}
                </>
              ) : (
                <>
                  <Link to={`/alerts?alert=${alert.id}`}>Alert A-{alert.id}</Link>,{" "}
                  {alert.priority ?? "no priority"}, {alertState(alert.state).label.toLowerCase()}
                  {alert.shelved_until && ` until ${formatDateTime(new Date(alert.shelved_until))}`}
                  , raised{" "}
                </>
              )}
              {formatDateTime(new Date(alert.raised_at))}
              {held && ", held during the outage"}
              {others > 0 && (
                <>
                  . <Link to={alertsUrl}>{others} more open</Link>
                </>
              )}
            </p>
          )}
          {alert && limit && <p className="s13">{alertText({ ...alert, conditions: [limit] })}</p>}
          {zone && limit?.source !== "zone" && (
            <p className="s13">
              Vibration zone {zone.zone}, {shortTag(zone.source_name)}
            </p>
          )}
          {settlingUntil && band !== "Unknown" && (
            <p className="s13">{settlingText(settlingUntil)}</p>
          )}
          {band === "Not running" && stoppedAt && (
            <p className="s13">Since {formatDateTime(new Date(stoppedAt))}</p>
          )}
          {closedAlert?.closed_at && (
            <p className="s13">
              Alert A-{closedAlert.id} closed {formatDateTime(new Date(closedAlert.closed_at))}
            </p>
          )}
        </Answer>
        <Answer
          label={past ? "Likely cause when raised" : "Likely cause"}
          value={
            waiting
              ? "Loading…"
              : cause
                ? cause.confirmed
                  ? causeName(cause)
                  : `Possibly ${causeName(cause).toLowerCase()}`
                : why
                  ? NOT_ASSESSED[why]
                  : deviates
                    ? known(diagnosis, "No clear match")
                    : "None"
          }
        >
          {!waiting && cause && !cause.confirmed && (
            <p className="s13">
              Not confirmed: {cause.not_measured.slice(0, 2).map(roleName).join(", ")} not measured
            </p>
          )}
          {!waiting && largest?.source_name && (!cause || !cause.explains_largest) && (
            <p className="s13">
              {cause ? "Does not explain the largest deviation, " : "Largest deviation: "}
              {shortTag(largest.source_name)}
            </p>
          )}
        </Answer>
        <Answer
          label="Time to limit"
          value={
            ahead
              ? together(forecastLine(ahead, forecastUnit))
              : loading
                ? "Loading…"
                : unknown
                  ? NOT_ASSESSED[unknown]
                  : deviates
                    ? "No forecast to a plant limit"
                    : "No limit ahead"
          }
        >
          {old && <p className="s13">{upperFirst(old)}</p>}
          {ahead && limitAlert && (
            <p className="s13">
              From <Link to={`/alerts?alert=${limitAlert.id}`}>alert A-{limitAlert.id}</Link>
            </p>
          )}
          {deadline.lead_days != null && (
            <p className="s13">
              <ActBy of={deadline} due={timedBy?.due} sentence />
            </p>
          )}
        </Answer>
        <Answer label="What to do" value={inHand ?? (waiting ? "Loading…" : todo())}>
          {inPreparation && (
            <p className="s13">
              <Link to={`/models/${inPreparation.id}/versions/${inPreparation.latest.version}`}>
                v{inPreparation.latest.version}, {inPreparation.latest.status.toLowerCase()}
              </Link>
            </p>
          )}
          {otherCase && (
            <p className="s13">
              <Link to={`/cases/${otherCase.id}`}>{otherCase.number}</Link> is for another alert
            </p>
          )}
          {cause && !returned && tasks.length > 0 && (
            <ul className="todo s13">
              {tasks.slice(0, 2).map((t) => (
                <li key={t.description}>{t.description}</li>
              ))}
            </ul>
          )}
        </Answer>
      </div>
      <div className="meta concl-facts">{facts}</div>
    </section>
  );
}
