import { useMemo } from "react";
import { Link } from "react-router-dom";

import { useCases } from "../../app/data";
import { locations } from "../../app/places";
import { flatten, nodesOfLevel, useScope } from "../../app/scope";
import { ScoringStale } from "../../components/ScoringStale";
import { BandPill, Empty, HealthBar, HowTo, PageHeader, Panel } from "../../components/ui";
import { worstFirst } from "./unitModel";

/** Every unit in scope, the one that needs attention first (ISA-101 level 2). */
export function UnitsPage() {
  const scope = useScope();
  const cases = useCases(true);
  const where = useMemo(() => locations(scope.tree), [scope.tree]);
  const units = worstFirst(nodesOfLevel(scope.node ? [scope.node] : scope.tree, "unit"));
  return (
    <>
      <PageHeader
        title="Units"
        sub={`${units.length} unit${units.length === 1 ? "" : "s"}, the one that needs attention first`}
        actions={
          <HowTo title="How to read this view">
            A unit takes the worst band and the lowest health of its equipment, so an alert on one
            pump is never hidden by healthy neighbours. Open a unit to see each piece of equipment.
          </HowTo>
        }
      />
      <ScoringStale />
      <Panel className="fill">
        {!scope.tree.length ? (
          <p className="sec s13">Loading…</p>
        ) : units.length === 0 ? (
          <Empty>No units in this scope. A model engineer adds them in Plant and equipment.</Empty>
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
                        <Link to={`/units/${u.id}`}>
                          <b>{u.name}</b>
                        </Link>
                        <br />
                        <span className="meta">{where.get(u.id)}</span>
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
                        {(cases.data ?? []).filter((c) => ids.has(c.asset_id)).length}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}
