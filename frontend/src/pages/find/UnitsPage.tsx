import { useMemo } from "react";

import { useOpenCases } from "../../app/data";
import { locations } from "../../app/places";
import { flatten, nodesOfLevel, useScope } from "../../app/scope";
import { ReadError, Reads } from "../../components/Reads";
import { known } from "../../components/readState";
import { ScoringStale } from "../../components/ScoringStale";
import {
  BandPill,
  Empty,
  HealthBar,
  HowTo,
  PageHeader,
  Panel,
  RecordLink,
} from "../../components/ui";
import { OutagesPanel } from "./Outages";
import { worstFirst } from "./unitModel";

/** Every unit in scope, the one that needs attention first (ISA-101 level 2). */
export function UnitsPage() {
  const scope = useScope();
  const cases = useOpenCases();
  const where = useMemo(() => locations(scope.tree), [scope.tree]);
  const units = worstFirst(nodesOfLevel(scope.node ? [scope.node] : scope.tree, "unit"));
  return (
    <>
      <PageHeader
        title="Units"
        actions={
          <HowTo title="How to read this view">
            A unit takes the worst band and the lowest health of its equipment.
          </HowTo>
        }
      />
      <ScoringStale />
      <Panel>
        <Reads of={[scope.read]}>
          <ReadError reads={[cases]} />
          {units.length === 0 ? (
            <Empty>No units in this scope.</Empty>
          ) : (
            <div className="tw">
              <table className="tb">
                <thead>
                  <tr>
                    <th>Unit</th>
                    <th>Band</th>
                    <th>Health</th>
                    <th className="r">Equipment</th>
                    <th className="r">In alert</th>
                    <th className="r">In watch</th>
                    <th className="r">Open alerts</th>
                    <th className="r">Open cases</th>
                  </tr>
                </thead>
                <tbody>
                  {units.map((u) => {
                    const equipment = flatten([u]).filter((n) => n.level === "equipment");
                    const ids = new Set(equipment.map((n) => n.id));
                    return (
                      <tr key={u.id}>
                        <td>
                          <RecordLink to={`/units/${u.id}`}>{u.name}</RecordLink>{" "}
                          <span className="sec">{where.get(u.id)}</span>
                        </td>
                        <td>
                          <BandPill band={u.band} />
                        </td>
                        <td>
                          <HealthBar health={u.health} band={u.band} />
                        </td>
                        <td className="r num">{equipment.length}</td>
                        <td className="r num">
                          {equipment.filter((n) => n.band === "Alert").length}
                        </td>
                        <td className="r num">
                          {equipment.filter((n) => n.band === "Watch").length}
                        </td>
                        <td className="r num">{u.open_alerts}</td>
                        <td className="r num">
                          {known(
                            cases,
                            (cases.data ?? []).filter((c) => ids.has(c.asset_id)).length,
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Reads>
      </Panel>
      <OutagesPanel />
    </>
  );
}
