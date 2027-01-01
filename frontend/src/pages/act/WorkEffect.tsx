import { useQuery } from "@tanstack/react-query";

import { type CaseDetail, type ModelEffect, fetchWorkEffect } from "../../api/cases";
import { fetchScores } from "../../api/models";
import { runningHours } from "../../app/words";
import { Chart } from "../../components/Chart";
import { trendPoints } from "../../components/chartData";
import { type ChartEvent, diZones } from "../../components/chartModel";
import { Panel } from "../../components/ui";

/** How much of the time before the work the chart shows. */
const BEFORE_MS = 3 * 86_400_000;

/** Did the work help? The deviation before the first action was done and since the last. */
export function WorkEffectPanels({ c }: { c: CaseDetail }) {
  const effect = useQuery({
    queryKey: ["cases", c.id, "effect"],
    queryFn: ({ signal }) => fetchWorkEffect(c.id, signal),
    enabled: c.actions.some((a) => a.done_at),
  }).data;
  if (!effect?.first_done) return null;
  const from = Date.parse(effect.first_done) - BEFORE_MS;
  const to = Date.parse(effect.until);
  const done: ChartEvent[] = c.actions.flatMap((a) =>
    a.done_at ? [{ t: Date.parse(a.done_at), kind: "work" as const, title: a.description }] : [],
  );
  return effect.models.map((m) => (
    <EffectPanel
      key={m.model_id}
      effect={m}
      limits={c.snapshot.models.find((s) => s.model_id === m.model_id)?.limits ?? null}
      named={effect.models.length > 1}
      from={from}
      to={to}
      done={done}
    />
  ));
}

function EffectPanel({
  effect,
  limits,
  named,
  from,
  to,
  done,
}: {
  effect: ModelEffect;
  limits: { warning: number; alert: number } | null;
  /** The case has several models: say which one this is. */
  named: boolean;
  from: number;
  to: number;
  done: ChartEvent[];
}) {
  const scores = useQuery({
    queryKey: ["scores", effect.model_id, "effect", from, to],
    queryFn: ({ signal }) =>
      fetchScores(effect.model_id, new Date(from), new Date(to), 600, signal),
  });
  return (
    <Panel
      title={`Deviation before and after the work${named ? `, ${effect.model}` : ""}`}
      actions={<span className="meta">{effectText(effect)}</span>}
    >
      <Chart
        from={from}
        to={to}
        height={200}
        yMin={0}
        yTitle="Deviation, %"
        unit="%"
        zones={limits ? diZones(limits.warning, limits.alert) : undefined}
        limits={
          limits
            ? [
                { value: limits.warning, cls: "lw" },
                { value: limits.alert, cls: "la" },
              ]
            : []
        }
        label="Deviation before and after the work"
        events={done}
        series={[
          {
            points: scores.data ? trendPoints(scores.data, "di") : [],
            cls: "pv",
            name: "Deviation Index",
            unit: "%",
          },
        ]}
      />
    </Panel>
  );
}

/** "Median 23.4 % before, 4.1 % after 36 running hours". */
function effectText({ before, after, running_h }: ModelEffect): string {
  const was =
    before === null ? "Not scored before the work" : `Median ${before.toFixed(1)} % before`;
  return after === null
    ? `${was}, not yet scored since`
    : `${was}, ${after.toFixed(1)} % after ${runningHours(running_h)}`;
}
