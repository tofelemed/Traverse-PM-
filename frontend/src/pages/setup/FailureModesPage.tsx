import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { errorMessages } from "../../api/client";
import {
  type FailureMode,
  fetchLibrary,
  fetchModeVersions,
  libraryFileUrl,
  retireMode,
  saveLeadTime,
} from "../../api/diagnostics";
import { useMe } from "../../app/session";
import { medianText } from "../diagnostics/forecastModel";
import { Count, FilterBar, FilterCheck, FilterSelect } from "../../components/filters";
import { NumberInput } from "../../components/NumberInput";
import { RowMenu } from "../../components/RowMenu";
import {
  Badge,
  Dialog,
  Empty,
  HowTo,
  KeyValues,
  PageHeader,
  Panel,
  Problems,
} from "../../components/ui";
import { canEditLibrary, NEED } from "../diagnostics/diagnosticsModel";
import { ModeForm } from "../library/ModeForm";
import { LibraryImportDialog } from "./LibraryImport";
import { useTypes } from "./setupModel";
import { formatDateTime } from "../../app/format";
import { unread } from "../../components/unread";

const DIRECTION: Record<string, string> = { up: "Rise", down: "Fall", any: "Any" };
const stamp = (iso: string) => formatDateTime(new Date(iso));

type Editing = { mode: FailureMode | null } | null;

/** "3, 2 before failure, lead 52 h", or "—". */
function evidenceText(m: FailureMode): string {
  const n = m.confirmed_cases ?? 0;
  if (!n) return "—";
  const parts = [`${n}`, `${m.acted_before_failure ?? 0} before failure`];
  if (m.median_lead_h != null) parts.push(`lead ${medianText(m.median_lead_h)}`);
  return parts.join(", ");
}

export function FailureModesPage() {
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
  const [editing, setEditing] = useState<Editing>(null);
  const [retiring, setRetiring] = useState<FailureMode | null>(null);
  const [planning, setPlanning] = useState<FailureMode | null>(null);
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
  const waiting = unread([types, all]);
  if (waiting) return waiting;

  const type = (types.data ?? []).find((t) => t.code === typeCode);
  const needs = !!selected?.symptoms.some((s) => s.need !== "usual");
  const roleName = (code: string) =>
    type?.roles.find((r) => r.code === code)?.name ?? code.replace(/_/g, " ");
  const count = (code: string) =>
    (all.data ?? []).filter((m) => m.asset_type === code && !m.retired_at).length;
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
              Each mode lists the sensors that move and in which direction. Diagnosis ranks the
              modes by how well the deviations match. A change makes a new version.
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
                              { label: "Parts and crew", onSelect: () => setPlanning(m) },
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
          {(selected.lead_days != null || !!selected.pf_cases) && <Timing mode={selected} />}
          <div className="half">
            <table className="tb" aria-label={`Symptoms of ${selected.name}`}>
              <thead>
                <tr>
                  <th>Symptom (role)</th>
                  <th>Direction</th>
                  <th className="num">Weight</th>
                  {needs && <th>If not measured</th>}
                </tr>
              </thead>
              <tbody>
                {selected.symptoms.map((s) => (
                  <tr key={s.role}>
                    <td className="wn">{roleName(s.role)}</td>
                    <td>{DIRECTION[s.direction] ?? s.direction}</td>
                    <td className="num">{s.weight}</td>
                    {needs && <td>{NEED[s.need]}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
            <table className="tb" aria-label={`Checks for ${selected.name}`}>
              <thead>
                <tr>
                  <th>Check</th>
                  <th>By</th>
                  <th>Needs</th>
                  <th className="num">Hours</th>
                </tr>
              </thead>
              <tbody>
                {selected.tasks.map((t, i) => (
                  <tr key={i}>
                    <td className="wn">
                      {t.description}{" "}
                      <span className="meta whole">{t.parts && `Parts: ${t.parts}`}</span>
                    </td>
                    <td>{t.by ?? "—"}</td>
                    <td>{t.needs ?? "—"}</td>
                    <td className="num">{t.hours ?? "—"}</td>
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
                    <td>{v.updated_by_name ?? "System"}</td>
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
          <p className="s13">Diagnosis stops ranking this mode. Closed cases keep it.</p>
          <Problems messages={retire.isError ? errorMessages(retire.error) : []} />
        </Dialog>
      )}
      {planning && <LeadTimeDialog mode={planning} onClose={() => setPlanning(null)} />}
      {importing && <LibraryImportDialog onClose={() => setImporting(false)} />}
    </>
  );
}

/** The time the repair needs beside the time the fault has left before (the P-F interval). */
function Timing({ mode }: { mode: FailureMode }) {
  const { lead_days: lead, pf_cases: seen, pf_shortest_h: shortest, pf_median_h: median } = mode;
  const late = lead != null && shortest != null && lead * 24 > shortest;
  return (
    <>
      <KeyValues
        rows={[
          ["Parts and crew", lead == null ? "Not set" : `${lead} day${lead === 1 ? "" : "s"}`],
          [
            "First deviation to failure",
            seen && median != null && shortest != null
              ? `${medianText(median)} median, ${medianText(shortest)} shortest (${seen} case${seen === 1 ? "" : "s"})`
              : "No failure seen yet",
          ],
        ]}
      />
      {late && (
        <p className="form-warning">
          Parts and crew take longer than the shortest warning seen. Consider a spare in stock.
        </p>
      )}
    </>
  );
}

function LeadTimeDialog({ mode, onClose }: { mode: FailureMode; onClose: () => void }) {
  const client = useQueryClient();
  const [days, setDays] = useState(mode.lead_days ?? NaN);
  const save = useMutation({
    mutationFn: () => saveLeadTime(mode.id, Number.isFinite(days) ? days : null),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["library"] });
      void client.invalidateQueries({ queryKey: ["models"] }); // the diagnoses name it
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Parts and crew: ${mode.name}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => save.mutate()}
          >
            Save
          </button>
        </>
      }
    >
      <div className="fld">
        <label htmlFor="lt-d">Days to have the parts and crew ready</label>
        <NumberInput id="lt-d" min={0} max={365} step={1} value={days} onChange={setDays} />
        <span className="meta">Cases of this failure mode start with it</span>
      </div>
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
