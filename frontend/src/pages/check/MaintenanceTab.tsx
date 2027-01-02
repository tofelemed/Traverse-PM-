import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import {
  type Maintenance,
  type MaintenanceIn,
  type MaintenanceKind,
  removeMaintenance,
  saveMaintenance,
} from "../../api/maintenance";
import { useAnnounce } from "../../app/liveContext";
import { formatRecorded, fromZoneInput, toZoneInput } from "../../app/format";
import {
  CHANGES_NORMAL,
  MAINTENANCE_LABEL,
  maintenanceProblems,
  useMaintenance,
} from "../../app/maintenance";
import { useCan } from "../../app/permissions";
import { useSeen } from "../../app/seen";
import { timeZoneLabel } from "../../app/timeRange";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { RowMenu } from "../../components/RowMenu";
import { Dialog, Empty, HowTo, Panel, Problems, RecordLink } from "../../components/ui";
import { unread } from "../../components/unread";

/** What was done on the equipment, for the trends and for the training of its models. */
export function MaintenanceTab({ assetId, code }: { assetId: number; code: string }) {
  const work = useMaintenance(assetId);
  const may = useCan()("record_maintenance");
  const [editing, setEditing] = useState<Maintenance | "new" | null>(null);
  const [removing, setRemoving] = useState<Maintenance | null>(null);
  const refresh = useRefresh(assetId);
  if (!work.data) return unread([work]);
  const at = (iso: string) => formatRecorded(new Date(iso));
  return (
    <Panel
      title="Maintenance"
      actions={
        <>
          <HowTo title="Maintenance and the models">
            Models learn nothing from the time between a fault and the end of its repair. Work that
            changed what is normal asks for a retrain.
          </HowTo>
          {may && (
            <button className="btn btn-s btn-sm" type="button" onClick={() => setEditing("new")}>
              Record maintenance
            </button>
          )}
        </>
      }
    >
      {work.data.length === 0 ? (
        <Empty>No maintenance recorded.</Empty>
      ) : (
        <div className="tw">
          <table className="tb">
            <caption className="sr">Maintenance of {code}</caption>
            <thead>
              <tr>
                <th>Work</th>
                <th>Fault since</th>
                <th>Started</th>
                <th>Ended</th>
                <th>Changed normal</th>
                <th>Case</th>
                {may && <th aria-label="Actions" />}
              </tr>
            </thead>
            <tbody>
              {work.data.map((w) => (
                <tr key={w.id}>
                  <td className="w">
                    {MAINTENANCE_LABEL[w.kind]}
                    {w.description && <span className="sec">, {w.description}</span>}
                  </td>
                  <td>{w.fault_from ? at(w.fault_from) : "—"}</td>
                  <td>{at(w.start_at)}</td>
                  <td>{w.end_at ? at(w.end_at) : "Under way"}</td>
                  <td>{w.new_baseline ? "Yes" : "No"}</td>
                  <td>
                    {w.case_id ? (
                      <RecordLink to={`/cases/${w.case_id}`}>{w.case_number}</RecordLink>
                    ) : (
                      "—"
                    )}
                  </td>
                  {may && (
                    <td className="r">
                      <RowMenu
                        of={`${MAINTENANCE_LABEL[w.kind]} of ${at(w.start_at)}`}
                        actions={[
                          { label: "Edit", onSelect: () => setEditing(w) },
                          { label: "Remove", danger: true, onSelect: () => setRemoving(w) },
                        ]}
                      />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <MaintenanceDialog
          assetId={assetId}
          code={code}
          entry={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {removing && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setRemoving(null)}
          title={`Remove the maintenance record of ${at(removing.start_at)}?`}
          consequence="Models can then learn from the time it covers."
          confirmLabel="Remove"
          danger
          onConfirm={async () => {
            await removeMaintenance(removing.id);
            await refresh("Maintenance removed");
          }}
        />
      )}
    </Panel>
  );
}

function useRefresh(assetId: number) {
  const client = useQueryClient();
  const announce = useAnnounce();
  return async (said: string) => {
    await client.invalidateQueries({ queryKey: ["maintenance", assetId] });
    // A changed baseline asks for a retrain, or no longer does.
    void client.invalidateQueries({ queryKey: ["model-reviews"] });
    void client.invalidateQueries({ queryKey: ["models"] });
    announce(said);
  };
}

const toInput = (iso: string | null | undefined) => (iso ? toZoneInput(new Date(iso)) : "");
const toIso = (text: string) => (text ? fromZoneInput(text).toISOString() : null);
const recorded = (w: Maintenance): MaintenanceIn => ({
  kind: w.kind,
  start_at: w.start_at,
  end_at: w.end_at,
  fault_from: w.fault_from,
  new_baseline: w.new_baseline,
  description: w.description,
});

function MaintenanceDialog({
  assetId,
  code,
  entry,
  onClose,
}: {
  assetId: number;
  code: string;
  entry: Maintenance | null;
  onClose: () => void;
}) {
  const [kind, setKind] = useState<MaintenanceKind>(entry?.kind ?? "repair");
  const [description, setDescription] = useState(entry?.description ?? "");
  const [started, setStarted] = useState(toInput(entry?.start_at));
  const [ended, setEnded] = useState(toInput(entry?.end_at));
  const [fault, setFault] = useState(toInput(entry?.fault_from));
  // Follows the kind of work until it is set by hand.
  const [changed, setChanged] = useState<boolean | null>(entry?.new_baseline ?? null);
  const [tried, setTried] = useState(false);
  const { seen, onError } = useSeen(entry ? recorded(entry) : undefined);
  const refresh = useRefresh(assetId);
  const body = {
    kind,
    description: description.trim(),
    start_at: toIso(started),
    end_at: toIso(ended),
    fault_from: toIso(fault),
    new_baseline: changed ?? CHANGES_NORMAL.has(kind),
  };
  const problems = tried ? maintenanceProblems(body) : {};
  const save = useMutation({
    mutationFn: (start_at: string) =>
      saveMaintenance(assetId, entry?.id ?? null, { ...body, start_at, seen }),
    onError,
    onSuccess: async () => {
      await refresh("Maintenance recorded");
      onClose();
    },
  });
  const time = (
    id: string,
    label: string,
    value: string,
    set: (text: string) => void,
    problem?: string,
    help?: string,
  ) => (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        className="in"
        type="datetime-local"
        value={value}
        aria-invalid={!!problem}
        onChange={(e) => set(e.target.value)}
      />
      {problem ? (
        <span className="err">{problem}</span>
      ) : (
        help && <span className="meta">{help}</span>
      )}
    </div>
  );
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={entry ? `Edit maintenance of ${code}` : `Record maintenance of ${code}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => {
              setTried(true);
              if (body.start_at && !Object.keys(maintenanceProblems(body)).length)
                save.mutate(body.start_at);
            }}
          >
            {entry ? "Save" : "Record"}
          </button>
        </>
      }
    >
      <div className="fld">
        <label htmlFor="mt-k">Work</label>
        <select
          id="mt-k"
          className="sl"
          value={kind}
          onChange={(e) => setKind(e.target.value as MaintenanceKind)}
        >
          {Object.entries(MAINTENANCE_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <div className="fld">
        <label htmlFor="mt-d">{kind === "other" ? "Description (required)" : "Description"}</label>
        <input
          id="mt-d"
          className="in"
          maxLength={500}
          value={description}
          placeholder="For example drive-end bearing replaced"
          onChange={(e) => setDescription(e.target.value)}
        />
        {problems.description && <span className="err">{problems.description}</span>}
      </div>
      <div className="fg">
        {time(
          "mt-s",
          "Started (required)",
          started,
          setStarted,
          problems.start_at,
          timeZoneLabel(),
        )}
        {time("mt-e", "Ended", ended, setEnded, problems.end_at, "Empty while under way")}
      </div>
      {time(
        "mt-f",
        "Fault since",
        fault,
        setFault,
        problems.fault_from,
        "When the equipment stopped being normal, if before the work",
      )}
      <label className="chk">
        <input
          type="checkbox"
          checked={body.new_baseline}
          onChange={(e) => setChanged(e.target.checked)}
        />
        <span>The work changed what is normal</span>
      </label>
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
