import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { errorMessages } from "../../api/client";
import {
  type FalseAlerts,
  type RuleFalseAlerts,
  type SuggestedLimits,
  estimateFalseAlerts,
  suggestLimits,
} from "../../api/models";
import type { AlertRulesIn } from "../../api/types";
import { HowTo, Panel, Problems } from "../../components/ui";

/** PHI's sensor alert level: a warning raised past it means the rule will rarely fire. */
const SENSOR_ALERT = 5;

function ruleName(r: RuleFalseAlerts): string {
  return r.kind === "di" ? "Deviation Index" : (r.source_name ?? `tag ${r.tag_id}`);
}

function limitText(r: RuleFalseAlerts, warning: number): string {
  return r.kind === "di" ? `${warning} %` : `|z| ${warning}`;
}

function perWeek(value: number): string {
  return value.toLocaleString("en-GB", { maximumFractionDigits: 2 });
}

/** The rules as they stand, settled for a moment, so typing does not send a request per key. */
function useSettled<T>(value: T, ms = 400): T {
  const [settled, setSettled] = useState(value);
  const key = JSON.stringify(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the key stands for the value
  }, [key, ms]);
  return settled;
}

/**
 * PHI-001 §7.6 on the limits screen: the false alerts the rules as set would raise on the
 * version's hold-out, rule by rule, from the same estimate the deploy check uses. Suggest
 * limits raises only the noisy rules, just enough, and shows each change for the engineer
 * to apply or not.
 */
export function FalseAlertPanel({
  versionId,
  rules,
  onApply,
}: {
  versionId: number;
  rules: AlertRulesIn;
  onApply: (rules: AlertRulesIn) => void;
}) {
  const settled = useSettled(rules);
  const complete = [rules.di, ...rules.sensors].every(
    (r) => Number.isFinite(r.warning) && Number.isFinite(r.alert),
  );
  const estimate = useQuery({
    enabled: complete,
    queryKey: ["false-alerts", versionId, JSON.stringify(settled)],
    queryFn: ({ signal }) => estimateFalseAlerts(versionId, settled, signal),
    placeholderData: (previous) => previous,
  });
  const [suggested, setSuggested] = useState<SuggestedLimits | null>(null);
  const suggest = useMutation({
    mutationFn: () => suggestLimits(versionId, rules),
    onSuccess: setSuggested,
  });
  const current = estimate.data;

  return (
    <Panel
      title="False alerts on the hold-out"
      actions={
        <HowTo title="False alerts on the hold-out" label="About false alerts">
          The hold-out is normal operation, so every alert on it is false. At most one a week per
          model is accepted.
        </HowTo>
      }
    >
      {!complete ? (
        <p className="sec s13">Counted once every limit is given.</p>
      ) : estimate.isPending ? (
        <p className="sec s13">Counting…</p>
      ) : estimate.isError ? (
        <Problems messages={errorMessages(estimate.error)} />
      ) : current ? (
        <Estimate estimate={current} />
      ) : null}
      {complete && current && !current.accepted && current.per_rule && !suggested && (
        <button
          className="btn btn-p"
          type="button"
          disabled={suggest.isPending}
          onClick={() => suggest.mutate()}
        >
          {suggest.isPending ? "Suggesting…" : "Suggest limits"}
        </button>
      )}
      <Problems messages={suggest.isError ? errorMessages(suggest.error) : []} />
      {suggested && (
        <Suggestion
          suggested={suggested}
          onApply={() => {
            onApply(suggested.rules);
            setSuggested(null);
          }}
          onDismiss={() => setSuggested(null)}
        />
      )}
    </Panel>
  );
}

function Estimate({ estimate }: { estimate: FalseAlerts }) {
  const noisy = estimate.rules.filter((r) => r.alerts > 0).sort((a, b) => b.alerts - a.alerts);
  return (
    <>
      <p role="status" className="s13">
        <span className={`pill${estimate.accepted ? "" : " p-warning"}`}>
          {perWeek(estimate.per_week)} a week
        </span>{" "}
        {estimate.accepted
          ? `Within the limit of ${estimate.allowed_per_week} a week.`
          : `Over the limit of ${estimate.allowed_per_week} a week: deployment is refused.`}{" "}
        <span className="sec">Hold-out {estimate.holdout_days} days.</span>
      </p>
      {estimate.uncertain && (
        <p className="form-warning" role="status">
          Uncertain: the hold-out covers less than a week.
        </p>
      )}
      {!estimate.per_rule && (
        <p className="sec s13">
          For the proposed limits only. Retrain to see each rule and suggested limits.
        </p>
      )}
      {noisy.length > 0 && (
        <table className="tb">
          <caption className="sr">False alerts per rule</caption>
          <thead>
            <tr>
              <th scope="col">Rule</th>
              <th scope="col">Warning</th>
              <th scope="col" className="num">
                A week
              </th>
            </tr>
          </thead>
          <tbody>
            {noisy.map((r) => (
              <tr key={r.tag_id ?? "di"}>
                <td>{ruleName(r)}</td>
                <td>{limitText(r, r.warning)}</td>
                <td className="num">{perWeek(r.per_week)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

function Suggestion({
  suggested,
  onApply,
  onDismiss,
}: {
  suggested: SuggestedLimits;
  onApply: () => void;
  onDismiss: () => void;
}) {
  const changes = suggested.after.rules
    .map((after, i) => ({ before: suggested.before.rules[i]!, after }))
    .filter(({ before, after }) => after.warning !== before.warning);
  const poorFit = changes.filter(
    ({ after }) => after.kind === "sensor" && after.warning > SENSOR_ALERT,
  );
  const stuck = suggested.after.rules.filter((r) => r.alerts > 0);
  return (
    <div className="notice" style={{ marginTop: 12 }}>
      <b>
        Suggested: {perWeek(suggested.after.per_week)} false alerts a week instead of{" "}
        {perWeek(suggested.before.per_week)}
      </b>
      <p className="sec s13" style={{ margin: "4px 0" }}>
        Each limit starts where it is and is raised only as far as it takes; the{" "}
        {suggested.after.rules.length - changes.length} other rules keep their limits.
      </p>
      <table className="tb">
        <caption className="sr">Suggested changes</caption>
        <thead>
          <tr>
            <th scope="col">Rule</th>
            <th scope="col">Warning</th>
            <th scope="col" className="num">
              A week
            </th>
          </tr>
        </thead>
        <tbody>
          {changes.map(({ before, after }) => (
            <tr key={after.tag_id ?? "di"}>
              <td>{ruleName(after)}</td>
              <td>
                {limitText(before, before.warning)} to {limitText(after, after.warning)}
              </td>
              <td className="num">
                {perWeek(before.per_week)} to {perWeek(after.per_week)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {poorFit.length > 0 && (
        <p className="form-warning" role="status">
          {poorFit.map(({ after }) => `${ruleName(after)} needs |z| ${after.warning}`).join("; ")}:
          above the alert level {SENSOR_ALERT}, so{" "}
          {poorFit.length === 1 ? "its rule" : "these rules"} will rarely fire. The model fits{" "}
          {poorFit.length === 1 ? "this sensor" : "these sensors"} poorly on normal operation;
          consider improving the model for {poorFit.length === 1 ? "it" : "them"}.
        </p>
      )}
      {!suggested.met && (
        <p className="form-warning" role="status">
          Even raised to 20 times their start, {stuck.map((r) => ruleName(r)).join(", ")} still
          raise false alerts: the hold-out may not be normal operation, or the model does not
          describe {stuck.length === 1 ? "this signal" : "these signals"}. Review the training and
          hold-out periods.
        </p>
      )}
      <span className="lifecycle">
        <button className="btn btn-s" type="button" onClick={onDismiss}>
          Keep my limits
        </button>
        <button className="btn btn-p" type="button" onClick={onApply}>
          Apply suggested limits
        </button>
      </span>
    </div>
  );
}
