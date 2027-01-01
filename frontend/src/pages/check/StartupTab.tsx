import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchStartCurve, fetchStarts } from "../../api/models";
import type { Alert, ModelDetail, StartCurve } from "../../api/types";
import { formatDateTime } from "../../app/format";
import { plainDescription, shortTag } from "../../app/words";
import { Chart, Legend, type Pt } from "../../components/Chart";
import { ChartGroupContext } from "../../components/chartModel";
import { FilterBar, FilterSelect } from "../../components/filters";
import { Empty, HowTo, Panel } from "../../components/ui";
import { unread } from "../../components/unread";

const MINUTE = 60_000;

type Point = StartCurve["band"][number];

/** One measure of the range over the start, in milliseconds since it. */
const line = (band: readonly Point[], of: "median" | "warn_low" | "warn_high"): Pt[] =>
  band.map((p) => [p.after_s * 1000, p[of]]);

/** A start of the machine, sensor by sensor, over the range of its earlier starts. */
export function StartupTab({ model, alert }: { model: ModelDetail; alert?: Alert }) {
  const starts = useQuery({
    queryKey: ["starts", model.id],
    queryFn: ({ signal }) => fetchStarts(model.id, signal),
    refetchInterval: 5 * MINUTE, // a new start is seen without loading the page again
  });
  const [pickedStart, setPickedStart] = useState("");
  const [pickedSensor, setPickedSensor] = useState("");
  const list = starts.data?.starts ?? [];
  const sensors = starts.data?.sensors ?? [];
  const start = list.find((s) => s.at === pickedStart) ?? list[0];
  const sensor =
    sensors.find((s) => String(s.tag_id) === pickedSensor) ??
    sensors.find((s) => s.tag_id === alert?.tag_id) ??
    sensors[0];
  const curve = useQuery({
    queryKey: ["starts", model.id, start?.at, sensor?.tag_id],
    queryFn: ({ signal }) => fetchStartCurve(model.id, start!.at, sensor!.tag_id, signal),
    enabled: !!start && !!sensor,
    refetchInterval: start?.settling ? MINUTE : false,
  });
  if (!starts.data) return unread([starts]);
  if (!start || !sensor)
    return (
      <Panel title="Start-up">
        <Empty>No starts in the last 90 days.</Empty>
      </Panel>
    );
  const label = `${shortTag(sensor.source_name)} ${plainDescription(sensor.source_name, sensor.description)}`;
  const band = curve.data?.band ?? [];
  const usual = band.flatMap((p): [number, number, number][] =>
    p.low === null || p.high === null ? [] : [[p.after_s * 1000, p.low, p.high]],
  );
  return (
    <Panel
      title="Start-up"
      actions={
        <HowTo title="Start-up">
          The usual range holds the middle 90 % of the {starts.data.learnt} starts the model learnt
          from. A sensor outside the warning limits for 15 minutes raises a warning.
        </HowTo>
      }
    >
      <FilterBar label="Start and sensor">
        <FilterSelect
          label="Start"
          all={null}
          wide
          value={start.at}
          onChange={setPickedStart}
          options={list.map((s) => ({
            value: s.at,
            label: `${formatDateTime(new Date(s.at))}${s.settling ? ", under way" : s.learnt ? ", learnt from" : ""}`,
          }))}
        />
        <FilterSelect
          label="Sensor"
          all={null}
          wide
          value={String(sensor.tag_id)}
          onChange={setPickedSensor}
          options={sensors.map((s) => ({
            value: String(s.tag_id),
            label: `${shortTag(s.source_name)} ${plainDescription(s.source_name, s.description)}`,
          }))}
        />
      </FilterBar>
      {!curve.data ? (
        unread([curve])
      ) : (
        // The axis counts from the start, so the chart is not part of the page's period.
        <ChartGroupContext.Provider value={null}>
          <Chart
            from={0}
            to={curve.data.settle_s * 1000}
            elapsed
            height={320}
            yTitle={`${label}${sensor.unit ? `, ${sensor.unit}` : ""}`}
            label={`${label} since the start of ${formatDateTime(new Date(start.at))}`}
            unit={sensor.unit}
            band={usual}
            bandName="Usual range"
            series={[
              {
                points: curve.data.actual.map((p) => [p.after_s * 1000, p.value]),
                cls: "pv1",
                name: "This start",
              },
              { points: line(band, "median"), cls: "est", name: "Usual" },
              { points: line(band, "warn_high"), cls: "lw", name: "Warning above" },
              { points: line(band, "warn_low"), cls: "lw", name: "Warning below" },
            ]}
          />
          <Legend
            items={[
              { label: "This start" },
              { cls: "ds", label: "Usual" },
              { cls: "bx", label: "Usual range" },
              { cls: "w", label: "Warning" },
            ]}
          />
        </ChartGroupContext.Provider>
      )}
    </Panel>
  );
}
