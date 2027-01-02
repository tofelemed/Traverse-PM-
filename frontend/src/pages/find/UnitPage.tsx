import { AssetMenu } from "../asset/AssetMenu";
import { settlingOf, worstModel } from "../asset/assetModel";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Navigate, useParams } from "react-router-dom";

import { fetchAllAlerts } from "../../api/alerts";
import { type ModelTrend, fetchScoresBelow } from "../../api/models";
import type { AssetNode } from "../../api/types";
import { useModels, useOpenCases, useSensorHealth } from "../../app/data";
import { formatDateTime, nameBeside } from "../../app/format";
import { outageLine, useOutagesOver } from "../../app/outages";
import { find, flatten, placeText, useScope } from "../../app/scope";
import { ScoringStale } from "../../components/ScoringStale";
import { ReadError, Reads } from "../../components/Reads";
import { known } from "../../components/readState";
import { trendPoints } from "../../components/chartData";
import { BandPill, Empty, HealthBar, HowTo, PageHeader, Panel } from "../../components/ui";

const DAY = 86_400_000;

export function UnitPage() {
  const { assetId } = useParams();
  const scope = useScope();
  const unit = find(scope.tree, Number(assetId));
  const cases = useOpenCases();
  const sensors = useSensorHealth(unit?.code ?? null);
  const models = useModels();
  const outages = useOutagesOver(unit?.id);
  const [now] = useState(() => Date.now());
  const trends = useQuery({
    queryKey: ["scores", "below", unit?.code, "spark7d"],
    queryFn: ({ signal }) =>
      fetchScoresBelow(unit!.code, new Date(now - 7 * DAY), new Date(now), 120, signal),
    enabled: !!unit,
  });
  const [hoverDay, setHoverDay] = useState<number | null>(null);
  const history = useQuery({
    queryKey: ["alerts", "unit", unit?.code],
    queryFn: async ({ signal }) =>
      (
        await fetchAllAlerts(
          { asset: unit!.code, includeClosed: true, severities: ["Alert"] }, // no warnings: they are on the watch list
          signal,
        )
      ).items,
    enabled: !!unit,
  });

  if (!scope.read.data) return <Reads of={[scope.read]}>{null}</Reads>;
  if (!unit) return <Navigate to="/units" replace />;
  if (unit.level === "equipment") return <Navigate to={`/assets/${unit.id}`} replace />;

  const equipment = flatten([unit]).filter((n) => n.level === "equipment");
  const ids = new Set(equipment.map((n) => n.id));
  const codes = new Set(equipment.map((n) => n.code));
  const scored = equipment.filter((n) => n.health !== null);
  const lowest = scored.length ? Math.min(...scored.map((n) => n.health!)) : null;
  const open = (history.data ?? []).filter((a) => !a.closed_at);
  const unack = open.filter(
    (a) => a.state === "Active-Unacknowledged" || a.state === "RTN-Unacknowledged",
  ).length;
  const unitSensors = (sensors.data ?? []).filter((s) => codes.has(s.asset_code));
  const good = unitSensors.filter((s) => s.status === "Good").length;
  const openCases = (cases.data ?? []).filter((c) => ids.has(c.asset_id)).length;

  const rowReads = (n: AssetNode) => {
    const id = worstModel(n.models)?.model_id;
    const model = models.data?.find((m) => m.id === id);
    const di = model?.runtime?.di ?? null;
    return {
      trend: trends.data?.find((t) => t.model_id === id),
      deviation: id ? known(models, di === null ? "n/a" : `${di.toFixed(1)} %`) : "n/a",
    };
  };

  // Open alerts at the end of each of the last 30 days.
  const days = Array.from({ length: 30 }, (_, i) => now - (29 - i) * DAY);
  const counts = days.map(
    (t) =>
      (history.data ?? []).filter(
        (a) => Date.parse(a.raised_at) <= t && (!a.closed_at || Date.parse(a.closed_at) > t),
      ).length,
  );
  const raisedOn = days.map(
    (t) =>
      (history.data ?? []).filter((a) => {
        const r = Date.parse(a.raised_at);
        return r <= t && r > t - DAY;
      }).length,
  );
  const top = 2 * Math.max(2, Math.ceil(Math.max(...counts) / 2)); // its half is labelled too

  return (
    <>
      <PageHeader
        parent={{ label: "Units", to: "/units" }}
        title={unit.name}
        sub={[placeText(scope.tree, unit.id), outageLine(outages.data ?? [])?.text]
          .filter(Boolean)
          .join(". ")}
        actions={
          <>
            <HowTo title="About the unit view">
              The unit takes the lowest health of its equipment. The trends show the Deviation Index
              over 7 days with its alert limit.
            </HowTo>
            <AssetMenu place={unit} />
          </>
        }
      />
      <ScoringStale />
      <ReadError reads={[cases, sensors, models, trends, outages]} />
      <section className="strip" aria-label="Unit summary">
        <div>
          <span className="l">Band</span>
          <span className="v">
            <BandPill band={unit.band} />
          </span>
        </div>
        <div>
          <span className="l">Unit health</span>
          <span className="v">{lowest === null ? "n/a" : Math.round(lowest)}</span>
        </div>
        <div>
          <span className="l">Open alerts</span>
          <span className="v">
            {known(history, open.length)}
            {history.data && <small>{unack} unacknowledged</small>}
          </span>
        </div>
        <div>
          <span className="l">Open cases</span>
          <span className="v">{known(cases, openCases)}</span>
        </div>
        <div>
          <span className="l">Sensors in scoring</span>
          <span className="v">{known(sensors, `${good} of ${unitSensors.length}`)}</span>
        </div>
      </section>
      {equipment.length ? (
        <section className="pnl uls" aria-label="Equipment in the unit">
          {equipment.map((n) => (
            <UnitRow key={n.id} node={n} now={now} {...rowReads(n)} />
          ))}
        </section>
      ) : (
        <Panel>
          <Empty>No equipment in this unit yet.</Empty>
        </Panel>
      )}
      <Panel
        title="Open alerts over time"
        id="oa-h"
        actions={
          <Link to="/alerts" className="btn btn-g btn-sm">
            View all
          </Link>
        }
      >
        <Reads of={[history]} rows={4}>
          <div className="ichart">
            <svg
              className="chart"
              viewBox="0 0 1100 200"
              role="img"
              aria-label={`Open alerts at the end of each day, last 30 days; now ${open.length}`}
              onPointerMove={(e) => {
                const box = e.currentTarget.getBoundingClientRect();
                const px = ((e.clientX - box.left) / box.width) * 1100;
                const i = Math.floor((px - 44) / 35);
                setHoverDay(i >= 0 && i < counts.length ? i : null);
              }}
              onPointerLeave={() => setHoverDay(null)}
            >
              <line className="g" x1="40" x2="1090" y1="20" y2="20" />
              <line className="g" x1="40" x2="1090" y1="90" y2="90" />
              <line className="ax" x1="40" x2="1090" y1="160" y2="160" />
              <text x="34" y="24" textAnchor="end">
                {top}
              </text>
              <text x="34" y="94" textAnchor="end">
                {top / 2}
              </text>
              <text x="34" y="164" textAnchor="end">
                0
              </text>
              {counts.map((c, i) => {
                const h = (c / top) * 140;
                return (
                  <rect
                    key={i}
                    className="bar"
                    x={44 + i * 35}
                    y={160 - h}
                    width={26}
                    height={h}
                    opacity={hoverDay === null || hoverDay === i ? 1 : 0.5}
                  />
                );
              })}
              <text x="40" y="184">
                {formatDateTime(new Date(days[0]!)).slice(0, 6)}
              </text>
              <text x="565" y="184" textAnchor="middle">
                {formatDateTime(new Date(days[15]!)).slice(0, 6)}
              </text>
              <text x="1090" y="184" textAnchor="end">
                {formatDateTime(new Date(now)).slice(0, 6)}
              </text>
            </svg>
            {hoverDay !== null && (
              <div
                className={`ichart-tip${hoverDay > 18 ? " left" : ""}`}
                style={{ left: `${((44 + hoverDay * 35 + 13) / 1100) * 100}%` }}
                aria-hidden="true"
              >
                <div className="ichart-tip-t">
                  {formatDateTime(new Date(days[hoverDay]!)).slice(0, 6)}
                </div>
                <div className="ichart-tip-r">
                  <span>Open at the end of the day</span>
                  <b>{counts[hoverDay]}</b>
                </div>
                <div className="ichart-tip-r">
                  <span>Raised that day</span>
                  <b>{raisedOn[hoverDay]}</b>
                </div>
              </div>
            )}
          </div>
        </Reads>
      </Panel>
    </>
  );
}

function UnitRow({
  node,
  now,
  trend,
  deviation,
}: {
  node: AssetNode;
  now: number;
  trend: ModelTrend | undefined;
  deviation: string;
}) {
  const alertLimit = trend?.alert_limit ?? null;
  const pts = trend ? trendPoints(trend, "di").filter((p) => p[1] !== null) : [];
  const vals = pts.map((p) => p[1]!);
  const top = Math.max(1, ...vals, alertLimit ?? 0) * 1.1;
  const x = (t: number) => ((t - (now - 7 * DAY)) / (7 * DAY)) * 300;
  const y = (v: number) => 54 - (v / top) * 50;
  const d = pts
    .map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]!).toFixed(1)}`)
    .join("");
  return (
    <Link className="ulr" to={`/assets/${node.id}`}>
      <span className="uln">
        <b>{node.code}</b> <span className="sec">{nameBeside(node.code, node.name)}</span>
      </span>
      <BandPill band={node.band} settlingUntil={settlingOf(node)} />
      <HealthBar health={node.health} band={node.band} />
      <svg
        className="spk"
        viewBox="0 0 300 56"
        preserveAspectRatio="none"
        role="img"
        aria-label={`Deviation Index of ${node.code}, last 7 days`}
      >
        {alertLimit !== null && <line x1="0" x2="300" y1={y(alertLimit)} y2={y(alertLimit)} />}
        <path d={d} />
      </svg>
      <span className="num">{deviation}</span>
    </Link>
  );
}
