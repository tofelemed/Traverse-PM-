import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { fetchUsers } from "../../api/admin";
import { errorMessages } from "../../api/client";
import {
  type FailureMode,
  fetchLibrary,
  fetchModeVersions,
  libraryFileUrl,
  retireMode,
} from "../../api/diagnostics";
import { useMe } from "../../app/session";
import { medianText } from "../diagnostics/forecastModel";
import { Count, FilterBar, FilterCheck, FilterSelect } from "../../components/filters";
import { RowMenu } from "../../components/RowMenu";
import {
  Badge,
  Dialog,
  Empty,
  HowTo,
  Loading,
  PageHeader,
  Panel,
  Problems,
} from "../../components/ui";
import { canEditLibrary } from "../diagnostics/diagnosticsModel";
import { ModeForm } from "../library/ModeForm";
import { LibraryImportDialog } from "./LibraryImport";
import { useTypes } from "./setupModel";
import { formatDateTime } from "../../app/format";
import { useCan } from "../../app/permissions";

const DIRECTION: Record<string, string> = { up: "Rise", down: "Fall", any: "Any" };
const stamp = (iso: string) => formatDateTime(new Date(iso));

type Editing = { mode: FailureMode | null } | null;

/** "3, 2 before failure, lead 52 h", or "None yet". */
function evidenceText(m: FailureMode): string {
  const n = m.confirmed_cases ?? 0;
  if (!n) return "None yet";
  const parts = [`${n}`, `${m.acted_before_failure ?? 0} before failure`];
  if (m.median_lead_h != null) parts.push(`lead ${medianText(m.median_lead_h)}`);
  return parts.join(", ");
}

export function FailureModesPage() {
  const seesUsers = useCan()("administration");
  const [params, setParams] = useSearchParams();
  const me = useMe();
  const may = canEditLibrary(me.data);
  const client = useQueryClient();
  const types = useTypes();
  const showRetired = params.get("retired") === "true";
  const all = useQuery({
    queryKey: ["library", "all", showRetired],
    queryFn: ({ signal }) => fetchLibrary(null, showRetired, signal),
  });
  const users = useQuery({
    queryKey: ["users"],
    queryFn: ({ signal }) => fetchUsers(signal),
    enabled: seesUsers,
    retry: false,
  });
  const [editing, setEditing] = useState<Editing>(null);
  const [retiring, setRetiring] = useState<FailureMode | null>(null);
  const [importing, setImporting] = useState(false);
  const typeCode = params.get("type") ?? types.data?.[0]?.code ?? null;
  const modes = (all.data ?? []).filter((m) => m.asset_type === typeCode);
  const selected = modes.find((m) => String(m.id) === params.get("mode")) ?? modes[0] ?? null;
  const versions = useQuery({
    queryKey: ["library", "versions", selected?.id],
    queryFn: ({ signal }) => fetchModeVersions(selected!.id, signal),
    enabled: !!selected,
  });
  const retire = useMutation({
    mutationFn: (m: FailureMode) => retireMode(m.id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["library"] });
      setRetiring(null);
    },
  });
  if (types.isPending || all.isPending) return <Loading what="the failure-mode library" />;

  const type = (types.data ?? []).find((t) => t.code === typeCode);
  const roleName = (code: string) =>
    type?.roles.find((r) => r.code === code)?.name ?? code.replace(/_/g, " ");
  const count = (code: string) =>
    (all.data ?? []).filter((m) => m.asset_type === code && !m.retired_at).length;
  const userName = (id: number | null) =>
    users.data?.find((u) => u.id === id)?.display_name ?? (id ? `User ${id}` : "System");
  const set = (key: string, value: string | null) => {
    if (value) params.set(key, value);
    else params.delete(key);
    if (key === "type") params.delete("mode");
    setParams(params, { replace: true });
  };

  return (
    <>
      <PageHeader
        title="Failure modes"
        actions={
          <>
            <HowTo title="Failure modes">
              Each mode lists the roles that move when it develops and in which direction. Diagnosis
              ranks the modes by how well the current deviations match. Changes create a new
              version; earlier diagnoses keep the version they used.
            </HowTo>
            <a className="btn btn-s" href={libraryFileUrl()} download>
              Export library
            </a>
            {may && (
              <button className="btn btn-s" type="button" onClick={() => setImporting(true)}>
                Import library
              </button>
            )}
            {may && type && (
              <button
                className="btn btn-p"
                type="button"
                onClick={() => setEditing({ mode: null })}
              >
                Add a failure mode
              </button>
            )}
          </>
        }
      />
      <Panel>
        <FilterBar
          end={<Count shown={modes.length} what={modes.length === 1 ? "mode" : "modes"} />}
        >
          <FilterSelect
            label="Equipment"
            wide
            all={null}
            value={typeCode ?? ""}
            options={(types.data ?? []).map((t) => ({
              value: t.code,
              label: `${t.name} (${count(t.code)})`,
            }))}
            onChange={(v) => set("type", v)}
          />
          <FilterCheck
            label="Show retired"
            checked={showRetired}
            onChange={(on) => set("retired", on ? "true" : null)}
          />
        </FilterBar>
        {modes.length === 0 ? (
          <Empty>No failure modes for this type yet.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Failure mode</th>
                  <th>ISO 14224</th>
                  <th className="num">Symptoms</th>
                  <th className="num">Checks</th>
                  <th title="True findings from closed cases; median lead time to the DCS alarm or failure">
                    Confirmed in cases
                  </th>
                  <th className="num">Version</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {modes.map((m) => {
                  const on = m.id === selected?.id;
                  return (
                    <tr key={m.id} className={on ? "on" : undefined} aria-selected={on}>
                      <td>
                        <button
                          type="button"
                          className="idc"
                          aria-pressed={on}
                          onClick={() => set("mode", String(m.id))}
                        >
                          {m.name}
                        </button>
                        {m.retired_at && <Badge>Retired</Badge>}
                      </td>
                      <td>{m.iso_code ?? "—"}</td>
                      <td className="num">{m.symptoms.length}</td>
                      <td className="num">{m.tasks.length}</td>
                      <td>{evidenceText(m)}</td>
                      <td className="num">{m.version}</td>
                      <td className="r">
                        {may && !m.retired_at && (
                          <RowMenu
                            of={m.name}
                            actions={[
                              { label: "Edit", onSelect: () => setEditing({ mode: m }) },
                              { label: "Retire", danger: true, onSelect: () => setRetiring(m) },
                            ]}
                          />
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {selected && (
        <Panel title={selected.name}>
          {selected.description && <p className="s13">{selected.description}</p>}
          <div className="half">
            <table className="tb" aria-label={`Symptoms of ${selected.name}`}>
              <thead>
                <tr>
                  <th>Symptom (role)</th>
                  <th>Direction</th>
                  <th className="num">Weight</th>
                </tr>
              </thead>
              <tbody>
                {selected.symptoms.map((s) => (
                  <tr key={s.role}>
                    <td className="wn">{roleName(s.role)}</td>
                    <td>{DIRECTION[s.direction] ?? s.direction}</td>
                    <td className="num">{s.weight}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <table className="tb" aria-label={`Checks for ${selected.name}`}>
              <thead>
                <tr>
                  <th>Check</th>
                </tr>
              </thead>
              <tbody>
                {selected.tasks.map((t, i) => (
                  <tr key={i}>
                    <td className="wn">{t}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <details className="s13" style={{ marginTop: 12 }}>
            <summary>Version history ({versions.data?.length ?? 0})</summary>
            <table className="tb">
              <thead>
                <tr>
                  <th className="num">Version</th>
                  <th>Change</th>
                  <th>By</th>
                  <th>Date</th>
                </tr>
              </thead>
              <tbody>
                {(versions.data ?? []).map((v) => (
                  <tr key={v.version}>
                    <td className="num">{v.version}</td>
                    <td className="wn">{v.comment || (v.version === 1 ? "Created" : "Changed")}</td>
                    <td>{userName(v.updated_by)}</td>
                    <td>{stamp(v.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </Panel>
      )}
      {editing && type && (
        <Dialog
          open
          wide
          onOpenChange={(o) => !o && setEditing(null)}
          title={editing.mode ? `Edit ${editing.mode.name}` : `Add a failure mode to ${type.name}`}
        >
          <div className="legacy">
            <ModeForm type={type} mode={editing.mode} onDone={() => setEditing(null)} />
          </div>
        </Dialog>
      )}
      {retiring && (
        <Dialog
          open
          onOpenChange={(o) => !o && setRetiring(null)}
          title={`Retire ${retiring.name}?`}
          footer={
            <>
              <button className="btn btn-s" type="button" onClick={() => setRetiring(null)}>
                Keep it
              </button>
              <button
                className="btn btn-d"
                type="button"
                disabled={retire.isPending}
                onClick={() => retire.mutate(retiring)}
              >
                Retire
              </button>
            </>
          }
        >
          <p className="s13">
            Diagnosis stops ranking this mode. Cases that confirmed it keep their record, and it can
            be seen again with Show retired.
          </p>
          <Problems messages={retire.isError ? errorMessages(retire.error) : []} />
        </Dialog>
      )}
      {importing && <LibraryImportDialog onClose={() => setImporting(false)} />}
    </>
  );
}
