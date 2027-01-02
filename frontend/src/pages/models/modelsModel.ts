/** Pure helpers behind model management and version detail (SCR-10, SCR-11). */

import type { LifecycleAction } from "../../api/models";
import type { AlertRulesIn, ModelSummary, VersionSummary } from "../../api/types";
import { formatLimit, toZoneInput } from "../../app/format";

export interface Choice {
  action: LifecycleAction;
  version: VersionSummary;
  label: string;
  consequence: string;
  danger: boolean;
}

/**
 * The lifecycle actions open to a model now (ARC Figure 7), each with the consequence the
 * confirmation states (PDS §6). The server checks them again.
 */
export function lifecycleChoices(model: ModelSummary): Choice[] {
  const out: Choice[] = [];
  const current = model.in_service;
  const latest = model.latest;
  if (latest.status === "Validated" && latest.id !== current?.id) {
    // With an approval step, deploying waits for it and sets the approved limits.
    if (!model.approval || model.approval === "approved") {
      const limits = model.approval ? " The approved alert limits come into force." : "";
      out.push({
        action: "deploy",
        version: latest,
        label: `Deploy v${latest.version}`,
        // Alerts belong to the model, not the version: they carry on under the new version.
        consequence:
          (!current
            ? `v${latest.version} scores and raises alerts from the next cycle.`
            : current.status === "Paused"
              ? `v${latest.version} replaces the paused v${current.version} from the next cycle. The model's alerts come back into service.`
              : `v${latest.version} replaces v${current.version} from the next cycle. Open alerts carry on.`) +
          limits,
        danger: false,
      });
    }
    out.push({
      action: "reject",
      version: latest,
      label: `Reject v${latest.version}`,
      consequence: `v${latest.version} can no longer be deployed. Its record is kept.`,
      danger: false,
    });
  }
  if (current?.status === "Deployed") {
    out.push({
      action: "pause",
      version: current,
      label: `Pause v${current.version}`,
      consequence:
        "Scoring stops until resumed. The equipment shows Unknown and its alerts go out of service. " +
        "Unless another model is in service, its vibration zones are not watched either.",
      danger: false,
    });
  }
  if (current?.status === "Paused") {
    out.push({
      action: "resume",
      version: current,
      label: `Resume v${current.version}`,
      consequence: "Scoring restarts at the next cycle.",
      danger: false,
    });
  }
  if (current) {
    out.push({
      action: "retire",
      version: current,
      label: `Retire v${current.version}`,
      consequence: "Scoring stops for good. The history is kept.",
      danger: true,
    });
  }
  return out;
}

/** Whether two sets of limits are the same, whatever the order of their sensors. */
export function sameLimits(a: AlertRulesIn, b: AlertRulesIn): boolean {
  const key = (r: AlertRulesIn) =>
    JSON.stringify([
      r.di.warning,
      r.di.alert,
      r.di.persistence_n,
      r.di.persistence_m,
      r.sensors.map((s) => [s.tag, s.warning, s.alert]).sort(),
    ]);
  return key(a) === key(b);
}

/** What a request changes, rule by rule, in words. */
export function changedLimits(
  before: AlertRulesIn,
  after: AlertRulesIn,
): { name: string; before: string; after: string }[] {
  const di = ({ di: r }: AlertRulesIn) =>
    `${formatLimit(r.warning)} % and ${formatLimit(r.alert)} %, ${r.persistence_n ?? 3} of ${r.persistence_m ?? 5} cycles`;
  const sensor = (rules: AlertRulesIn, tag: string) => {
    const r = rules.sensors.find((s) => s.tag === tag);
    return r ? `|z| ${formatLimit(r.warning)} and ${formatLimit(r.alert)}` : "No rule";
  };
  const tags = [...new Set([...before.sensors, ...after.sensors].map((s) => s.tag))];
  return [
    { name: "Deviation Index", before: di(before), after: di(after) },
    ...tags.map((tag) => ({ name: tag, before: sensor(before, tag), after: sensor(after, tag) })),
  ].filter((r) => r.before !== r.after);
}

/** "3.0" alerts a week, from those raised in 30 days. */
export function alertRate(alertsIn30Days: number): string {
  return ((alertsIn30Days * 7) / 30).toFixed(1);
}

/** "2026-10-21T14:05" for a datetime-local input, in the browser's time zone. */
export function toLocalInput(date: Date): string {
  return toZoneInput(date);
}

/** Versions with a trained model can be re-scored; the server makes the final check. */
export function canRescore(version: VersionSummary): boolean {
  return !["Draft", "Training", "Failed"].includes(version.status);
}
