import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { nameBeside } from "../../app/format";
import { ScoringStale } from "../../components/ScoringStale";
import { Count, FilterBar, FilterSearch, FilterSelect } from "../../components/filters";
import { Criticality } from "../../components/Criticality";
import { Empty, HowTo, Kpis, PageHeader, Panel, Pill, RecordLink } from "../../components/ui";
import { useCan } from "../../app/permissions";
import { locations } from "../../app/places";
import { unread } from "../../components/unread";
import { READINESS, type Readiness, useEquipmentSetup } from "./setupModel";

export function EquipmentRegisterPage() {
  const may = useCan();
  const { rows, reads, scope } = useEquipmentSetup();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const type = params.get("type") ?? "";
  const only = params.get("readiness") as Readiness | null;
  const set = (changes: Record<string, string>) =>
    setParams(
      (c) => {
        const p = new URLSearchParams(c);
        for (const [k, v] of Object.entries(changes)) {
          if (v) p.set(k, v);
          else p.delete(k);
        }
        return p;
      },
      { replace: true },
    );
  const where = useMemo(() => locations(scope.tree), [scope.tree]);
  const waiting = unread(reads);
  if (waiting) return waiting;

  const typeNames = [...new Set(rows.map((r) => r.type?.name).filter(Boolean))] as string[];
  const count = (k: Readiness) => rows.filter((r) => r.readiness === k).length;
  const toggle = (k: Readiness) => set({ readiness: only === k ? "" : k });
  const needle = q.trim().toLowerCase();
  const shown = rows.filter(
    (r) =>
      (!only || r.readiness === only) &&
      (!type || r.type?.name === type) &&
      (!needle ||
        r.node.code.toLowerCase().includes(needle) ||
        r.node.name.toLowerCase().includes(needle)),
  );

  return (
    <>
      <PageHeader
        title="Equipment register"
        actions={
          <>
            <HowTo title="Readiness">
              Missing required roles: a role that the template needs has no tag. Model waiting for
              review: trained, not deployed. Cannot score: deployed, not running.
            </HowTo>
            {may("registry") && (
              <>
                <Link className="btn btn-s" to="/setup/plant?import=1">
                  Import workbook
                </Link>
                <Link className="btn btn-p" to="/setup/equipment/new">
                  Add equipment
                </Link>
              </>
            )}
          </>
        }
      />
      <ScoringStale />
      <Kpis
        cols={4}
        label="Readiness"
        items={[
          {
            label: "Ready and scoring",
            value: count("ready"),
            tone: "success",
            onClick: () => toggle("ready"),
            pressed: only === "ready",
          },
          {
            label: "Missing required roles",
            value: count("roles"),
            tone: "warning",
            onClick: () => toggle("roles"),
            pressed: only === "roles",
          },
          {
            label: "Model waiting for review",
            value: count("review"),
            tone: "warning",
            onClick: () => toggle("review"),
            pressed: only === "review",
          },
          {
            label: "Cannot score",
            value: count("cannot"),
            tone: "unknown",
            onClick: () => toggle("cannot"),
            pressed: only === "cannot",
          },
        ]}
      />
      <Panel>
        <FilterBar
          end={<Count shown={shown.length} of={rows.length} what="equipment" />}
          onClear={(q || type || only) && (() => set({ q: "", type: "", readiness: "" }))}
        >
          <FilterSearch placeholder="Tag or name" value={q} onChange={(v) => set({ q: v })} />
          <FilterSelect
            label="Type"
            value={type}
            options={typeNames}
            onChange={(v) => set({ type: v })}
          />
        </FilterBar>
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th>Equipment</th>
                <th className="only-wide">Type</th>
                <th>Criticality</th>
                <th className="only-wide">Location</th>
                <th className="num">Roles mapped</th>
                <th className="num">History</th>
                <th>Model</th>
                <th>Readiness</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.node.id}>
                  <td className="nm">
                    <RecordLink to={`/assets/${r.node.id}`}>{r.node.code}</RecordLink>{" "}
                    <span className="sec">{nameBeside(r.node.code, r.node.name)}</span>
                  </td>
                  <td className="only-wide">
                    {r.type?.name ?? <span className="sec">Not set</span>}
                  </td>
                  <td>
                    <Criticality of={r.node} />
                  </td>
                  <td className="sec wn only-wide">{where.get(r.node.id)}</td>
                  <td className="num">
                    <Link to={`/setup/tags?asset=${r.node.id}`}>
                      {r.rolesMapped} of {r.rolesTotal}
                    </Link>
                  </td>
                  <td className="num">{r.historyDays ? `${r.historyDays} days` : "None"}</td>
                  <td className="nm">
                    {r.model ? (
                      <Link to={`/models/${r.model.id}/versions/${r.model.latest.version}`}>
                        v{r.model.latest.version} {r.model.latest.status.toLowerCase()}
                      </Link>
                    ) : (
                      "None"
                    )}
                  </td>
                  <td className="nm">
                    <Pill tone={READINESS[r.readiness].tone}>{READINESS[r.readiness].label}</Pill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {shown.length === 0 && <Empty>No equipment matches.</Empty>}
        </div>
      </Panel>
    </>
  );
}
