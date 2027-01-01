import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { type CaseAction, fetchCasePeople, planAction } from "../../api/cases";
import type { WorkDetails } from "../../api/diagnostics";
import { errorMessages } from "../../api/client";
import { DOERS, MACHINE_STATES } from "../../app/work";
import { NumberInput } from "../../components/NumberInput";
import { Dialog, Problems } from "../../components/ui";

/** Who does an action of a case and by when, and what its work takes. */
export function PlanDialog({
  caseId,
  action,
  due: ownDue,
  children,
  onClose,
}: {
  caseId: number;
  action: CaseAction;
  /** The action's own date, where the one shown may be its case's. */
  due: string | null;
  children?: ReactNode;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [owner, setOwner] = useState<number | null>(action.owner_id);
  const [due, setDue] = useState(ownDue ?? "");
  const [work, setWork] = useState<WorkDetails>({
    by: action.by,
    needs: action.needs,
    parts: action.parts,
    hours: action.hours,
  });
  const people = useQuery({
    queryKey: ["cases", caseId, "people"],
    queryFn: ({ signal }) => fetchCasePeople(caseId, signal),
  });
  const save = useMutation({
    mutationFn: () =>
      planAction(caseId, action.id, {
        owner_id: owner,
        due: due || null,
        ...work,
        parts: work.parts?.trim() || null,
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["cases"] });
      onClose();
    },
  });
  const choice = (
    id: string,
    label: string,
    value: string | null,
    options: readonly string[],
    onChange: (value: string | null) => void,
  ) => (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        className="sl"
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value || null)}
      >
        <option value="">Not known</option>
        {options.map((o) => (
          <option key={o}>{o}</option>
        ))}
      </select>
    </div>
  );
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Plan: ${action.description}`}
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
      {children}
      <div className="fg">
        <div className="fld">
          <label htmlFor="pl-o">Owner</label>
          <select
            id="pl-o"
            className="sl"
            value={owner ?? ""}
            onChange={(e) => setOwner(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">Nobody yet</option>
            {action.owner_id !== null && !people.data?.some((p) => p.id === action.owner_id) && (
              <option value={action.owner_id}>{action.owner}</option>
            )}
            {people.data?.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="pl-d">Due</label>
          <input
            id="pl-d"
            className="in"
            type="date"
            value={due}
            onChange={(e) => setDue(e.target.value)}
          />
        </div>
        {choice("pl-b", "Done by", work.by, DOERS, (by) => setWork({ ...work, by }))}
        {choice("pl-n", "Equipment must be", work.needs, MACHINE_STATES, (needs) =>
          setWork({ ...work, needs }),
        )}
        <div className="fld">
          <label htmlFor="pl-h">Hours</label>
          <NumberInput
            id="pl-h"
            min={0}
            step={0.5}
            value={work.hours ?? NaN}
            onChange={(v) => setWork({ ...work, hours: Number.isFinite(v) ? v : null })}
          />
        </div>
        <div className="fld">
          <label htmlFor="pl-p">Parts</label>
          <input
            id="pl-p"
            className="in"
            maxLength={200}
            value={work.parts ?? ""}
            onChange={(e) => setWork({ ...work, parts: e.target.value })}
          />
        </div>
      </div>
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
