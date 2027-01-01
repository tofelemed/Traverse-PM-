import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { Permission } from "../../api/auth";
import { fetchRules } from "../../api/admin";
import { fetchLibrary } from "../../api/diagnostics";
import { fetchIngestionHealth } from "../../api/ingestion";
import { useCan } from "../../app/permissions";
import { flatten } from "../../app/scope";
import { HowTo, PageHeader, Panel, Pill, RecordLink } from "../../components/ui";
import { useEquipmentSetup, useUnmapped } from "./setupModel";
import { unread } from "../../components/unread";
import { formatDate } from "../../app/format";

type StepKey = "hierarchy" | "equipment" | "tags" | "mapping" | "history" | "models";

interface Card {
  key: StepKey;
  title: string;
  value: string;
  done: boolean;
  /** Still being worked out: neither complete nor needing attention yet. */
  pending?: boolean;
  to: string;
}

interface Attention {
  kind: string;
  text: ReactNode;
  action: string;
  to: string;
  needs: Permission;
}

function fmtDate(iso: string): string {
  return formatDate(new Date(iso));
}

export function SetupOverviewPage() {
  const may = useCan();
  const seesSources = may("registry");
  const { rows, reads, tags, coverage, coverageKnown, scope } = useEquipmentSetup();
  const unmapped = useUnmapped();
  const library = useQuery({
    queryKey: ["library", "all"],
    queryFn: ({ signal }) => fetchLibrary(null, false, signal),
  });
  const rules = useQuery({
    queryKey: ["dq", "rules", "global"],
    queryFn: ({ signal }) => fetchRules("global", signal),
  });
  const ingestion = useQuery({
    queryKey: ["ingestion", "health"],
    queryFn: ({ signal }) => fetchIngestionHealth(signal),
    enabled: seesSources,
  });

  const waiting = unread([...reads, ...(seesSources ? [unmapped] : []), library]);
  if (waiting) return waiting;

  const nodes = flatten(scope.tree);
  const sites = nodes.filter((n) => n.level === "site").length;
  const units = nodes.filter((n) => n.level === "unit").length;
  const allTags = tags.data ?? [];
  const rolesTotal = rows.reduce((a, r) => a + r.rolesTotal, 0);
  const rolesMapped = rows.reduce((a, r) => a + r.rolesMapped, 0);
  const withHistory = rows.filter((r) => r.historyDays).length;
  const longest = Math.max(0, ...rows.map((r) => r.historyDays ?? 0));
  const deployed = rows.filter((r) => r.model?.in_service).length;
  const unmappedCount = unmapped.data?.length ?? 0;

  const cards: Card[] = [
    {
      key: "hierarchy",
      to: "/setup/plant",
      title: "1. Plant hierarchy",
      value: `${sites} site${sites === 1 ? "" : "s"}, ${units} unit${units === 1 ? "" : "s"}`,
      done: units > 0,
    },
    {
      key: "equipment",
      to: "/setup/plant?view=list",
      title: "2. Equipment",
      value: `${rows.length} equipment`,
      done: rows.length > 0 && rows.every((r) => r.type && r.node.criticality),
    },
    {
      key: "tags",
      to: "/setup/tags",
      title: "3. Tags",
      value: `${allTags.length} registered`,
      done: allTags.length > 0 && unmappedCount === 0,
    },
    {
      key: "mapping",
      to: "/setup/tags",
      title: "4. Tag mapping",
      value: `${rolesMapped} of ${rolesTotal}`,
      done: rows.every((r) => r.missingRequired.length === 0),
    },
    {
      key: "history",
      to: "/setup/history",
      title: "5. Historical data",
      value: !coverageKnown ? "Checking…" : longest ? `${longest} days` : "None yet",
      done: coverageKnown && rows.length > 0 && withHistory === rows.length,
      pending: !coverageKnown,
    },
    {
      key: "models",
      to: "/models",
      title: "6. Models",
      value: `${deployed} deployed`,
      done: rows.length > 0 && rows.every((r) => r.readiness === "ready"),
    },
  ];
  const attention: Attention[] = [
    ...(unmapped.data ?? []).slice(0, 3).map((u) => ({
      kind: "Tags",
      text: (
        <>
          <b>{u.source_name}</b> is arriving but not registered
        </>
      ),
      action: "Register",
      to: "/setup/tags?tab=unmapped",
      needs: "registry" as const,
    })),
    ...rows
      .filter((r) => !r.node.criticality)
      .map((r) => ({
        kind: "Equipment",
        text: `${r.node.code} has no criticality: its alerts are ranked as C, the lowest`,
        action: "Classify",
        to: `/setup/plant?node=${r.node.id}`,
        needs: "registry" as const,
      })),
    ...rows
      .filter((r) => r.missingRequired.length)
      .map((r) => ({
        kind: "Mapping",
        text: `${r.node.code} has no tag for ${r.missingRequired.map((x) => x.replace(/_/g, " ")).join(", ")}`,
        action: "Map",
        to: `/setup/tags?asset=${r.node.id}`,
        needs: "registry" as const,
      })),
    ...rows
      .filter((r) => !r.historyDays && r.tags.length)
      .map((r) => ({
        kind: "History",
        text: `${r.node.code} has no stored history`,
        action: "Upload",
        to: "/setup/history?upload=1",
        needs: "registry" as const,
      })),
    ...rows
      .filter((r) => r.readiness === "review" || r.readiness === "no-model")
      .map((r) => ({
        kind: "Models",
        text:
          r.readiness === "review"
            ? `${r.node.code} v${r.model?.latest.version} is waiting for review`
            : `${r.node.code} has no model yet`,
        action: r.readiness === "review" ? "Review" : "Build",
        to: r.model
          ? `/models/${r.model.id}/versions/${r.model.latest.version}`
          : `/models/new/build/1?asset=${encodeURIComponent(r.node.code)}`,
        needs: "models" as const,
      })),
  ];

  const cov = coverage.data ?? [];
  const firstTs = cov.reduce<string | null>(
    (a, c) => (a === null || c.first_ts < a ? c.first_ts : a),
    null,
  );
  const lastTs = cov.reduce<string | null>(
    (a, c) => (a === null || c.last_ts > a ? c.last_ts : a),
    null,
  );

  const days = firstTs && lastTs ? `${fmtDate(firstTs)} to ${fmtDate(lastTs)}, ` : "";
  const more: Record<StepKey, string> = {
    hierarchy: "",
    equipment: [
      plural(rows.filter((r) => !r.type).length, "without a type"),
      plural(rows.filter((r) => !r.node.criticality).length, "without a criticality"),
    ]
      .filter(Boolean)
      .join(", "),
    tags: plural(unmappedCount, "arriving but not registered"),
    mapping: plural(
      rows.filter((r) => r.missingRequired.length).length,
      "equipment missing a required role",
    ),
    history: coverageKnown
      ? `${days}${withHistory} of ${rows.length} equipment, ${cov.length} of ${allTags.length} tags`
      : coverage.isError
        ? "The stored data could not be read"
        : "",
    models: [
      plural(rows.filter((r) => r.readiness === "review").length, "waiting for review"),
      plural(rows.filter((r) => r.readiness === "cannot").length, "cannot score"),
      plural(rows.filter((r) => r.readiness === "no-model").length, "equipment without a model"),
    ]
      .filter(Boolean)
      .join(", "),
  };
  const sources = ingestion.data?.sources ?? [];
  const connected = sources.length > 0 && sources.some((s) => !s.stale);
  const overrides = Object.keys(rules.data?.overrides ?? {}).length;
  const modes = library.data ?? [];

  return (
    <>
      <PageHeader
        title="Setup checklist"
        actions={
          <HowTo title="How setup works" label="How setup works">
            Equipment gets a health score once its tags are mapped, its history is uploaded and its
            model is deployed.
          </HowTo>
        }
      />
      <Panel title="Steps">
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th>Step</th>
                <th>State</th>
                <th>Now</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {cards.map((c) => (
                <tr key={c.key}>
                  <td>
                    <RecordLink to={c.to}>{c.title}</RecordLink>
                  </td>
                  <td>
                    <Pill tone={c.pending ? "neutral" : c.done ? "success" : "warning"}>
                      {c.pending ? "Checking" : c.done ? "Complete" : "Needs attention"}
                    </Pill>
                  </td>
                  <td>{c.value}</td>
                  <td className="sec wn">{more[c.key]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      {attention.length > 0 && (
        <Panel title={`Needs your attention (${attention.length})`}>
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Step</th>
                  <th>What is missing</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {attention.slice(0, 10).map((a, i) => (
                  <tr key={i}>
                    <td>{a.kind}</td>
                    <td className="wn">{a.text}</td>
                    <td className="r">{may(a.needs) && <Link to={a.to}>{a.action}</Link>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
      <Panel title="Shared settings">
        <div className="tw">
          <table className="tb">
            <tbody>
              <tr>
                <td>
                  <RecordLink to="/library">Failure modes</RecordLink>
                </td>
                <td>{modes.length} modes</td>
              </tr>
              <tr>
                <td>
                  <RecordLink to="/sensors?tab=rules">Data-quality rules</RecordLink>
                </td>
                <td>
                  {overrides === 0 ? "Default rules" : `${overrides} changed from the default`}
                </td>
              </tr>
              {seesSources && (
                <tr>
                  <td>
                    <RecordLink to="/system/ingestion">Live data</RecordLink>
                  </td>
                  <td>
                    {ingestion.data
                      ? connected
                        ? `${sources.length} gateway${sources.length === 1 ? "" : "s"}, ${sources.reduce((a, s) => a + s.tags, 0)} tags receiving`
                        : "No live data"
                      : ingestion.isError
                        ? "The state of the gateways could not be read"
                        : "Checking…"}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Panel>
    </>
  );
}

function plural(n: number, what: string): string {
  return n ? `${n} ${what}` : "";
}
