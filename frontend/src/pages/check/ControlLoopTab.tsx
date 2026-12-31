import { useState } from "react";

import { errorMessages } from "../../api/client";
import type { Instrument, Loop, LoopResult } from "../../api/loops";
import { formatDateTime, formatDuration } from "../../app/format";
import { useCan } from "../../app/permissions";
import { NE107_CODE } from "../../app/words";
import { Chart, Legend, type Pt } from "../../components/Chart";
import { Empty, KeyValues, Loading, Panel, Pill, Problems } from "../../components/ui";
import { LinkLoopsDialog } from "./LinkLoopsDialog";
import {
  GRADE,
  MODE,
  conditionText,
  figures,
  history,
  notAssessed,
  stictionText,
  tagOf,
  useAssetLoops,
  verdictText,
} from "./loopModel";

/** What the plant's other applications say about the loop and its instruments. */
export function ControlLoopTab({
  assetId,
  code,
  from,
  to,
}: {
  assetId: number;
  code: string;
  from: number;
  to: number;
}) {
  const loops = useAssetLoops(assetId, from);
  const mayLink = useCan()("registry");
  const [linking, setLinking] = useState(false);
  if (loops.isError) return <Problems messages={errorMessages(loops.error)} />;
  if (!loops.data) return <Loading what="control loop" />;
  const { loops: found, instruments } = loops.data;
  const link = mayLink && (
    <button className="btn btn-s btn-sm" type="button" onClick={() => setLinking(true)}>
      Link loops
    </button>
  );
  return (
    <>
      {found.length + instruments.length === 0 ? (
        <Panel title="Control loop" actions={link}>
          <Empty>
            No control loop or instrument is linked to this equipment.
            {!mayLink && " A model engineer can link one."}
          </Empty>
        </Panel>
      ) : (
        <>
          <p className="sec s13">
            Reported by the plant&apos;s control loop and instrument applications. It is evidence
            beside the model&apos;s conclusion, not part of it.
          </p>
          {found.map((loop, i) => (
            <LoopPanel
              key={`${loop.site}/${loop.loop_id}`}
              loop={loop}
              from={from}
              to={to}
              actions={i === 0 && link}
            />
          ))}
          <InstrumentsPanel
            instruments={instruments}
            now={to}
            actions={found.length === 0 && link}
          />
        </>
      )}
      {linking && (
        <LinkLoopsDialog assetId={assetId} code={code} onClose={() => setLinking(false)} />
      )}
    </>
  );
}

function LoopPanel({
  loop,
  from,
  to,
  actions,
}: {
  loop: Loop;
  from: number;
  to: number;
  actions: React.ReactNode;
}) {
  const last = loop.results.at(-1);
  if (!last)
    return (
      <Panel title={`Control loop ${loop.loop_id}`} actions={actions}>
        <Empty>No result is stored for this loop.</Empty>
      </Panel>
    );
  const grade = GRADE[last.grade];
  const judged = (value: (r: LoopResult) => number | null): Pt[] =>
    loop.results.map((r) => [
      Date.parse(r.window_end),
      r.grade === "NOT_ASSESSABLE" ? null : value(r),
    ]);
  const shown = loop.results.some((r) => {
    const end = Date.parse(r.window_end);
    return end >= from && end <= to;
  });
  return (
    <Panel
      title={
        <>
          Control loop {loop.loop_id}{" "}
          {loop.stale ? (
            <Pill tone="unknown">No recent result</Pill>
          ) : (
            <Pill tone={grade.tone}>{grade.label}</Pill>
          )}
        </>
      }
      actions={actions}
    >
      <KeyValues
        rows={[
          ["Verdict", verdictText(last.diagnosis)],
          ["Valve sticking", stictionText(last)],
          ["Control mode", last.control_mode ? MODE[last.control_mode] : "Not evaluated"],
          [
            "Period",
            `${formatDuration(Date.parse(last.window_end) - Date.parse(last.window_start))} to ${formatDateTime(new Date(last.window_end))}${loop.stale ? ". Nothing newer has arrived" : ""}`,
          ],
          ...(last.recommendation ? [["What to do", last.recommendation] as [string, string]] : []),
          ...figures(last),
        ]}
      />
      {shown ? (
        <>
          <Chart
            from={from}
            to={to}
            width={1100}
            height={150}
            yMin={0}
            yMax={1}
            yTitle="Evidence, 0 to 1"
            label={`Evidence of a fault in loop ${loop.loop_id}`}
            hatched={notAssessed(loop.results)}
            series={[
              { points: judged((r) => r.confidence), cls: "est", name: "Any fault" },
              { points: judged((r) => r.stiction_score), cls: "pv", name: "Valve sticking" },
            ]}
          />
          <Legend
            items={[
              { label: "Valve sticking" },
              { cls: "ds", label: "Any fault" },
              { cls: "st-off", label: "Not assessed" },
            ]}
          />
          <p className="meta">
            Each point covers the 12 hours before it. The evidence is a score, not a probability of
            failure.
          </p>
        </>
      ) : (
        <Empty>No result falls in the period shown.</Empty>
      )}
    </Panel>
  );
}

function Status({ status }: { status: Instrument["status"] }) {
  const ne = NE107_CODE[status];
  return (
    <span className="ne">
      {ne?.code && <span className={`diag ${ne.cls}`}>{ne.code}</span>}
      {status}
    </span>
  );
}

function InstrumentsPanel({
  instruments,
  now,
  actions,
}: {
  instruments: Instrument[];
  now: number;
  actions: React.ReactNode;
}) {
  const past = history(instruments);
  return (
    <Panel title="Instruments (NE 107)" actions={actions}>
      {instruments.length === 0 ? (
        <Empty>No instrument is linked.</Empty>
      ) : (
        <div className="tw">
          <table className="tb">
            <caption className="sr">Instruments of this equipment</caption>
            <thead>
              <tr>
                <th>Instrument</th>
                <th>Condition</th>
                <th>As of</th>
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {instruments.map((i) => (
                <tr key={`${i.site}/${i.device_id}`}>
                  <td className="mono">{tagOf(i)}</td>
                  <td>
                    <Status status={i.status} />
                  </td>
                  <td>{formatDateTime(new Date(i.verified_at))}</td>
                  <td className="sec">
                    {i.why_unknown
                      ? `${i.why_unknown}. Last known: ${i.last_known}`
                      : i.changes_only
                        ? "Last reported change"
                        : "Confirmed"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {past.length > 0 && (
        <div className="tw">
          <table className="tb">
            <caption className="sr">Conditions reported in this period</caption>
            <thead>
              <tr>
                <th>Instrument</th>
                <th>Condition</th>
                <th>Report</th>
                <th>Began</th>
                <th>Ended</th>
                <th className="r">Duration</th>
              </tr>
            </thead>
            <tbody>
              {past.map((c) => (
                <tr key={`${c.tag}/${c.started_at}/${c.status}`}>
                  <td className="mono">{c.tag}</td>
                  <td>
                    <Status status={c.status} />
                  </td>
                  <td>
                    {conditionText(c)}
                    {c.code && <span className="sec">, code {c.code}</span>}
                    {c.cause && <div className="sec s13">Cause: {c.cause}</div>}
                    {c.remedy && <div className="sec s13">Remedy: {c.remedy}</div>}
                  </td>
                  <td>{formatDateTime(new Date(c.started_at))}</td>
                  <td>{c.ended_at ? formatDateTime(new Date(c.ended_at)) : "Still active"}</td>
                  <td className="r num">
                    {formatDuration(
                      (c.ended_at ? Date.parse(c.ended_at) : now) - Date.parse(c.started_at),
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
