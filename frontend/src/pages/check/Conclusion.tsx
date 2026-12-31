import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { CaseSummary } from "../../api/cases";
import { fetchDiagnosis } from "../../api/diagnostics";
import type { Forecast } from "../../api/forecasts";
import type { Alert, ModelDetail } from "../../api/types";
import { formatDateTime } from "../../app/format";
import { alertState } from "../../app/words";
import type { Band } from "../../components/status";
import { Panel, Pill } from "../../components/ui";
import { bandTone } from "../../components/tones";
import { forecastLine } from "../diagnostics/forecastModel";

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

/**
 * What the person who opens the equipment needs first: its state, the likely cause, the time
 * left and what to do (ISO 13374 state detection, health assessment, prognosis, advisory).
 * The evidence is in the trends and tabs below.
 */
export function Conclusion({
  model,
  health,
  band,
  alert,
  openCase,
  forecast,
  facts,
  picker,
  onTab,
}: {
  model: ModelDetail | undefined;
  health: number | null;
  band: Band | null;
  alert: Alert | undefined;
  openCase: CaseSummary | undefined;
  forecast: Forecast | undefined;
  facts: ReactNode;
  picker?: ReactNode;
  onTab: (tab: "diagnosis" | "forecast") => void;
}) {
  // Without a score nothing may be said about cause or time (NE 107: no false "good").
  const blind = !model?.in_service || band === "Unknown" || band === null;
  const deviates = !!alert || band === "Alert" || band === "Watch";
  const diagnosis = useQuery({
    queryKey: ["models", model?.id, "diagnosis", "latest"],
    queryFn: ({ signal }) => fetchDiagnosis(model!.id, null, signal),
    enabled: !!model && deviates,
  });
  const modes = (diagnosis.data?.modes ?? []).filter((m) => !m.insufficient_evidence);
  const cause = modes[0];
  const di = model?.runtime?.di;
  const waiting = deviates && diagnosis.isPending && !!model;
  return (
    <Panel title="Conclusion" id="cn-h" actions={picker}>
      <div className="concl">
        <Answer
          label="State"
          value={
            <span
              style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "0 12px" }}
            >
              <span className="bigh">{health === null ? "n/a" : Math.round(health)}</span>
              <Pill tone={bandTone(band)}>{band ?? "Not monitored"}</Pill>
            </span>
          }
        >
          <p className="meta">
            {di !== null && di !== undefined ? `Deviation Index ${di.toFixed(1)} %` : "Not scored"}
          </p>
          {alert && (
            <p className="s13">
              <Link to={`/alerts?alert=${alert.id}`}>Alert A-{alert.id}</Link>,{" "}
              {alert.priority ?? "no priority"}, {alertState(alert.state).label.toLowerCase()} since{" "}
              {formatDateTime(new Date(alert.raised_at))}
            </p>
          )}
        </Answer>
        <Answer
          label="Likely cause"
          value={
            waiting
              ? "Loading…"
              : cause
                ? cause.mode.name
                : blind
                  ? "Cannot be assessed"
                  : deviates
                    ? "No failure mode matches"
                    : "None: the sensors follow the model"
          }
        >
          {cause && (
            <p className="meta">
              Match {Math.round(cause.score ?? 0)} %, explains {Math.round(cause.explained * 100)} %
              of the deviation{modes[1] ? `. Next: ${modes[1].mode.name}` : ""}
            </p>
          )}
          {blind && model?.runtime?.reason && <p className="meta">{model.runtime.reason}</p>}
          {deviates && model && (
            <button className="btn btn-g btn-sm" type="button" onClick={() => onTab("diagnosis")}>
              See the evidence
            </button>
          )}
        </Answer>
        <Answer
          label="Time to limit"
          value={
            forecast
              ? forecastLine(forecast)
              : blind
                ? "Cannot be assessed"
                : deviates
                  ? "No forecast yet"
                  : "No limit approached"
          }
        >
          {forecast ? (
            <p className="meta">Forecast of {formatDateTime(new Date(forecast.at))}</p>
          ) : (
            alert && (
              <p className="meta">
                Alerts are forecast by themselves when a limit is ahead and a day of data exists.
              </p>
            )
          )}
          {model && (forecast || !blind) && (
            <button className="btn btn-g btn-sm" type="button" onClick={() => onTab("forecast")}>
              {forecast ? "See the forecast" : "Run a forecast"}
            </button>
          )}
        </Answer>
        <Answer
          label="What to do"
          value={
            openCase ? (
              <>
                <Link to={`/cases/${openCase.id}`}>{openCase.number}</Link>,{" "}
                {openCase.status.toLowerCase()}
              </>
            ) : cause ? (
              "Check, then open a case"
            ) : blind ? (
              model ? (
                "Restore the readings the model needs"
              ) : (
                "Build a model"
              )
            ) : deviates ? (
              "Check the readings"
            ) : (
              "Nothing needed"
            )
          }
        >
          {cause && cause.mode.tasks.length > 0 && (
            <ul className="todo s13">
              {cause.mode.tasks.slice(0, 3).map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          )}
        </Answer>
      </div>
      <div className="meta concl-facts">{facts}</div>
    </Panel>
  );
}
