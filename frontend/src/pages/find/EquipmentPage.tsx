import { useMemo } from "react";
import { useSearchParams } from "react-router-dom";

import type { ModelSummary } from "../../api/types";
import { nameBeside } from "../../app/format";
import { useModels, useSensorHealth } from "../../app/data";
import { locations } from "../../app/places";
import { useScope } from "../../app/scope";
import { UNCLASSIFIED } from "../../app/words";
import { settlingOf } from "../asset/assetModel";
import { ScoringStale } from "../../components/ScoringStale";
import { ReadError, Reads } from "../../components/Reads";
import { known } from "../../components/readState";
import { Criticality } from "../../components/Criticality";
import {
  BandPill,
  Empty,
  HealthBar,
  HowTo,
  Kpis,
  PageHeader,
  Panel,
  RecordLink,
} from "../../components/ui";
import { BANDS } from "../../components/status";
import { Count, FilterBar, FilterSearch, FilterSelect } from "../../components/filters";
import { downloadCsv } from "../../app/csv";

export function EquipmentPage() {
  const scope = useScope();
  const models = useModels();
  const sensors = useSensorHealth();
  const [params, setParams] = useSearchParams();
  const band = params.get("band");
  const q = params.get("q") ?? "";
  const type = params.get("type") ?? "";
  const crit = params.get("criticality") ?? "";
  const set = (changes: Record<string, string>) => {
    for (const [k, v] of Object.entries(changes)) {
      if (v) params.set(k, v);
      else params.delete(k);
    }
    setParams(params, { replace: true });
  };
  const where = useMemo(() => locations(scope.tree), [scope.tree]);

  const all = scope.equipment;
  const types = [
    ...new Set(all.map((n) => n.asset_type_name ?? n.asset_type).filter(Boolean)),
  ] as string[];
  const rows = all.filter((n) => {
    const needle = q.trim().toLowerCase();
    if (band && (n.band ?? "Not monitored") !== band) return false;
    if (type && (n.asset_type_name ?? n.asset_type) !== type) return false;
    if (crit && (n.criticality ?? UNCLASSIFIED) !== crit) return false;
    return (
      !needle || n.code.toLowerCase().includes(needle) || n.name.toLowerCase().includes(needle)
    );
  });
  const modelOf = useMemo(() => {
    const first = new Map<string, ModelSummary>();
    for (const m of models.data ?? []) if (!first.has(m.asset_code)) first.set(m.asset_code, m);
    return first;
  }, [models.data]);
  const coverageOf = useMemo(() => {
    const counts = new Map<string, { good: number; all: number }>();
    for (const s of sensors.data ?? []) {
      if (!s.models.length) continue;
      const c = counts.get(s.asset_code) ?? { good: 0, all: 0 };
      counts.set(s.asset_code, { good: c.good + Number(s.status === "Good"), all: c.all + 1 });
    }
    return counts;
  }, [sensors.data]);
  const model = (code: string) => modelOf.get(code);
  const coverage = (code: string) => {
    const c = coverageOf.get(code);
    return c ? `${c.good} of ${c.all}` : "—";
  };
  const count = (b: string) => all.filter((n) => n.band === b).length;
  const pick = (b: string) => set({ band: band === b ? "" : b });

  const exportCsv = () =>
    downloadCsv("equipment.csv", [
      [
        "Tag",
        "Name",
        "Location",
        "Type",
        "Criticality",
        "Band",
        "Health",
        "Deviation %",
        "Coverage",
        "Open alerts",
        "Model",
      ],
      ...rows.map((n) => {
        const m = model(n.code);
        return [
          n.code,
          n.name,
          where.get(n.id) ?? "",
          n.asset_type_name ?? n.asset_type ?? "",
          n.criticality ?? "",
          n.band ?? "Not monitored",
          n.health === null ? "" : Math.round(n.health),
          m?.runtime?.di?.toFixed(1) ?? "",
          coverage(n.code),
          n.open_alerts,
          m ? `${m.name} v${m.in_service?.version ?? m.latest.version}` : "",
        ];
      }),
    ]);

  return (
    <>
      <PageHeader
        title="Equipment"
        actions={
          <HowTo title="How to read this view">
            Band and health come from the live model. Good sensors are those usable in the last
            cycle.
          </HowTo>
        }
      />
      <ScoringStale />
      <Reads of={[scope.read]}>
        <Kpis
          label="Band totals"
          items={[
            {
              label: "In alert",
              value: count("Alert"),
              tone: "danger",
              onClick: () => pick("Alert"),
              pressed: band === "Alert",
            },
            {
              label: "In watch",
              value: count("Watch"),
              tone: "warning",
              onClick: () => pick("Watch"),
              pressed: band === "Watch",
            },
            {
              label: "Unknown",
              value: count("Unknown"),
              tone: "unknown",
              onClick: () => pick("Unknown"),
              pressed: band === "Unknown",
            },
            {
              label: "Healthy",
              value: count("Healthy"),
              tone: "neutral",
              onClick: () => pick("Healthy"),
              pressed: band === "Healthy",
            },
            {
              label: "Not running",
              value: count("Not running"),
              tone: "neutral",
              onClick: () => pick("Not running"),
              pressed: band === "Not running",
            },
          ]}
        />
        <Panel>
          <FilterBar
            onClear={
              (q || type || crit || band) &&
              (() => set({ q: "", type: "", criticality: "", band: "" }))
            }
            end={
              <>
                <Count shown={rows.length} of={all.length} what="equipment" />
                <button
                  className="btn btn-s"
                  type="button"
                  disabled={!scope.read.data || !models.data || !sensors.data}
                  onClick={exportCsv}
                >
                  Export CSV
                </button>
              </>
            }
          >
            <FilterSearch placeholder="Tag or name" value={q} onChange={(v) => set({ q: v })} />
            <FilterSelect
              label="Type"
              value={type}
              options={types}
              onChange={(v) => set({ type: v })}
            />
            <FilterSelect
              label="Criticality"
              value={crit}
              options={["A", "B", "C", UNCLASSIFIED]}
              onChange={(v) => set({ criticality: v })}
            />
            <FilterSelect
              label="Band"
              value={band ?? ""}
              options={[...BANDS, "Not monitored"]}
              onChange={(v) => set({ band: v })}
            />
          </FilterBar>
          <ReadError reads={[models, sensors]} />
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Equipment</th>
                  <th className="only-wide">Location</th>
                  <th className="only-wide">Type</th>
                  <th>Criticality</th>
                  <th>Band</th>
                  <th>Health</th>
                  <th className="r">Deviation</th>
                  <th className="r">Good sensors</th>
                  <th className="r">Open alerts</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((n) => {
                  const m = model(n.code);
                  return (
                    <tr key={n.id}>
                      <td className="nm">
                        <RecordLink to={`/assets/${n.id}`}>{n.code}</RecordLink>{" "}
                        <span className="sec">{nameBeside(n.code, n.name)}</span>
                      </td>
                      <td className="sec wn only-wide">{where.get(n.id)}</td>
                      <td className="wn only-wide">{n.asset_type_name ?? n.asset_type ?? "—"}</td>
                      <td>
                        <Criticality of={n} />
                      </td>
                      <td>
                        <BandPill band={n.band} settlingUntil={settlingOf(n)} />
                      </td>
                      <td>
                        <HealthBar health={n.health} band={n.band} />
                      </td>
                      <td className="r num">
                        {known(
                          models,
                          m?.runtime?.di === null || m?.runtime?.di === undefined
                            ? "n/a"
                            : `${m.runtime.di.toFixed(1)} %`,
                        )}
                      </td>
                      <td className="r num">{known(sensors, coverage(n.code))}</td>
                      <td className="r num">{n.open_alerts}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {rows.length === 0 && <Empty>No equipment matches these filters.</Empty>}
          </div>
        </Panel>
      </Reads>
    </>
  );
}
