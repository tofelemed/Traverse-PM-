import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { endExclusion } from "../../api/admin";
import { fetchAllTags } from "../../api/registry";
import { useSensorHealth } from "../../app/data";
import { formatDateTime } from "../../app/format";
import { useCan } from "../../app/permissions";
import { flatten, useScope } from "../../app/scope";
import { NE107_CODE, plainDescription, shortTag } from "../../app/words";
import { Reads } from "../../components/Reads";
import { ScoringStale } from "../../components/ScoringStale";
import { Count, FilterBar, FilterCheck, FilterSelect } from "../../components/filters";
import { Empty, HowTo, Kpis, PageHeader, Panel, RecordLink } from "../../components/ui";
import { useFirstRows } from "../../components/useFirstRows";
import { ExcludeDialog } from "./ExcludeDialog";

const ORDER = ["Failure", "Out of specification", "Function check", "Maintenance required", "Good"];
const RULES: Record<string, string> = {
  bad_quality: "Bad quality from source",
  stale: "Stale, no new sample",
  manual_exclusion: "Manual exclusion",
  out_of_range: "Outside the instrument range",
  flatline: "Frozen value",
  spike: "Spike, sample removed",
  uncertain_quality: "Uncertain quality from source",
  override: "Flatline overridden: kept in scoring",
  none: "No rule triggered",
};
const EFFECT: Record<string, string> = {
  used: "Used",
  used_flagged: "Used, flagged",
  excluded: "Left out",
  sample_excluded: "Sample removed",
};

function reason(rule: string, effect: string): string {
  return RULES[rule] ?? (rule ? rule.replace(/_/g, " ") : effect || "—");
}

export function SensorHealthPage() {
  const scope = useScope();
  const mayExclude = useCan()("sensor_exclusion");
  const client = useQueryClient();
  // null until the plant is read: the chosen scope is known by then
  const health = useSensorHealth(scope.read.data ? scope.node?.code : null);
  const tags = useQuery({
    queryKey: ["tags", "all"],
    queryFn: ({ signal }) => fetchAllTags(signal),
  });
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const equipment = params.get("equipment") ?? "";
  const showGood = params.get("good") === "yes" || status === "Good";
  const set = (changes: Record<string, string>) => {
    for (const [k, v] of Object.entries(changes)) {
      if (v) params.set(k, v);
      else params.delete(k);
    }
    setParams(params, { replace: true });
  };
  const [excluding, setExcluding] = useState<{ id: number; name: string } | null>(null);
  const end = useMutation({
    mutationFn: (id: number) => endExclusion(id),
    onSuccess: () =>
      void client.invalidateQueries({
        predicate: (q) => ["sensors", "models"].includes(String(q.queryKey[0])),
      }),
  });

  const assetIds = useMemo(
    () => new Map(flatten(scope.tree).map((n) => [n.code, n.id])),
    [scope.tree],
  );
  const descriptions = useMemo(
    () => new Map((tags.data ?? []).map((t) => [t.id, t.description])),
    [tags.data],
  );
  const codes = new Set(scope.equipment.map((n) => n.code));
  const inScope = (health.data ?? []).filter((s) => scope.ids === null || codes.has(s.asset_code));
  const count = (st: string) => inScope.filter((s) => s.status === st).length;
  const rows = inScope
    .filter(
      (s) =>
        (showGood || s.status !== "Good" || s.exclusion) &&
        (!status || s.status === status) &&
        (!equipment || s.asset_code === equipment),
    )
    .sort(
      (a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || a.since.localeCompare(b.since),
    );
  const list = useFirstRows(rows);
  const bad = inScope.filter((s) => s.status !== "Good");
  const affected = new Set(bad.flatMap((s) => s.models)).size;
  const equipmentCodes = [...new Set(inScope.map((s) => s.asset_code))].sort();

  const kpi = (st: string, tone: "danger" | "warning" | "info") => ({
    label: st,
    value: count(st),
    tone,
    pressed: status === st,
    onClick: () => set({ status: status === st ? "" : st }),
  });

  return (
    <>
      <PageHeader
        title="Sensor health"
        actions={
          <HowTo title="How to read this view">
            Categories follow NAMUR NE 107. The last column says whether scoring uses the sensor
            now. An exclusion needs a reason and an end time.
          </HowTo>
        }
      />
      <ScoringStale />
      <Reads of={[health, scope.read]}>
        <Kpis
          cols={4}
          label="Sensor status totals"
          items={[
            kpi("Failure", "danger"),
            kpi("Out of specification", "warning"),
            kpi("Function check", "warning"),
            kpi("Maintenance required", "info"),
          ]}
        />
        <Panel>
          <FilterBar
            onClear={
              (status || equipment || showGood) &&
              (() => set({ status: "", equipment: "", good: "" }))
            }
            end={
              <Count
                shown={rows.length}
                of={inScope.length}
                what={`${rows.length === 1 && inScope.length === 1 ? "sensor" : "sensors"}, ${affected} model${affected === 1 ? "" : "s"} affected`}
              />
            }
          >
            <FilterSelect
              label="Equipment"
              value={equipment}
              options={equipmentCodes}
              onChange={(v) => set({ equipment: v })}
            />
            <FilterSelect
              label="Status"
              value={status}
              options={ORDER}
              onChange={(v) => set({ status: v })}
            />
            <FilterCheck
              label="Show good sensors"
              checked={showGood}
              onChange={(v) =>
                set({ good: v ? "yes" : "", status: status === "Good" ? "" : status })
              }
            />
          </FilterBar>
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Status</th>
                  <th>Tag</th>
                  <th>Description</th>
                  <th>Equipment</th>
                  <th>Reason</th>
                  <th className="only-wide">Since</th>
                  <th>Scoring</th>
                  <th>
                    <span className="sr">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.shown.map((s) => {
                  const ne = NE107_CODE[s.status];
                  const id = assetIds.get(s.asset_code);
                  const why = s.exclusion
                    ? `Manual: ${s.exclusion.reason}, until ${formatDateTime(new Date(s.exclusion.expires_at)).slice(0, 6)}`
                    : reason(s.rule, s.effect);
                  return (
                    <tr key={s.tag_id}>
                      <td className="nm">
                        <span className="ne">
                          {ne?.code && <span className={`diag ${ne.cls}`}>{ne.code}</span>}
                          {s.status}
                        </span>
                      </td>
                      <td>{shortTag(s.source_name)}</td>
                      <td className="wn">
                        {plainDescription(s.source_name, descriptions.get(s.tag_id) ?? "")}
                      </td>
                      <td>
                        {id ? (
                          <RecordLink to={`/assets/${id}?tab=sensors`}>{s.asset_code}</RecordLink>
                        ) : (
                          s.asset_code
                        )}
                      </td>
                      <td className="wn">{why}</td>
                      <td className="num sec only-wide">{formatDateTime(new Date(s.since))}</td>
                      <td className="sec">{EFFECT[s.effect] ?? s.effect}</td>
                      <td className="r">
                        {!mayExclude ? null : s.exclusion ? (
                          <button
                            className="btn btn-s"
                            type="button"
                            disabled={end.isPending}
                            onClick={() => end.mutate(s.exclusion!.id)}
                          >
                            End
                          </button>
                        ) : (
                          <button
                            className="btn btn-s"
                            type="button"
                            onClick={() => setExcluding({ id: s.tag_id, name: s.source_name })}
                          >
                            Exclude
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {rows.length === 0 && (
              <Empty>
                {status || equipment
                  ? "No sensor matches these filters."
                  : "Every sensor in this scope is Good."}
              </Empty>
            )}
          </div>
          {list.more}
        </Panel>
      </Reads>
      {excluding && (
        <ExcludeDialog
          tagId={excluding.id}
          name={excluding.name}
          onClose={() => setExcluding(null)}
        />
      )}
    </>
  );
}
