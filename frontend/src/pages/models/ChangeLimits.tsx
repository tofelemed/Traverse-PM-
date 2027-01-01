import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { errorMessages } from "../../api/client";
import { requestApproval, saveAlertRules } from "../../api/models";
import type { ModelDetail, VersionDetail } from "../../api/types";
import { useAnnounce } from "../../app/liveContext";
import { Dialog, Problems } from "../../components/ui";
import { alertRules, draftFromModel, stepProblems, withRules } from "./builderModel";
import { FalseAlertPanel } from "./FalseAlerts";
import { LimitFields } from "./LimitFields";
import { sameLimits } from "./modelsModel";

/**
 * New alert limits for the version in service. Where a second engineer approves models, the
 * limits are sent for approval and come into force with it.
 */
export function ChangeLimitsButton({
  model,
  version,
}: {
  model: ModelDetail;
  version: VersionDetail;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="btn btn-s" onClick={() => setOpen(true)}>
        Change limits
      </button>
      {open && <ChangeLimits model={model} version={version} onClose={() => setOpen(false)} />}
    </>
  );
}

function ChangeLimits({
  model,
  version,
  onClose,
}: {
  model: ModelDetail;
  version: VersionDetail;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const noteId = useId();
  const [inForce] = useState(() => draftFromModel({ ...model, versions: [version] }));
  const [draft, setDraft] = useState(inForce);
  const [note, setNote] = useState("");
  const rules = alertRules(draft);
  const problems = stepProblems(5, draft);
  const approval = !!model.approval_required;
  const save = useMutation({
    mutationFn: () =>
      approval ? requestApproval(version.id, rules, note.trim()) : saveAlertRules(model.id, rules),
    onSuccess: async () => {
      const name = `${model.asset_code} / ${model.name}`;
      announce(approval ? `New limits of ${name} sent for approval` : `Limits of ${name} changed`);
      await client.invalidateQueries({
        predicate: (q) => ["models", "alerts", "assets"].includes(String(q.queryKey[0])),
      });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={onClose}
      wide
      title={`Change the limits of ${model.asset_code} / ${model.name}`}
      footer={
        <>
          <button type="button" className="btn btn-s" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-p"
            disabled={
              save.isPending || problems.length > 0 || sameLimits(rules, alertRules(inForce))
            }
            onClick={() => save.mutate()}
          >
            {approval ? "Request approval" : "Save limits"}
          </button>
        </>
      }
    >
      {approval && (
        <p className="s13" style={{ marginTop: 0 }}>
          The new limits come into force when a second model engineer approves them.
        </p>
      )}
      <LimitFields draft={draft} setDraft={setDraft} />
      <div style={{ marginTop: 12 }}>
        <FalseAlertPanel
          versionId={version.id}
          rules={rules}
          onApply={(suggested) => setDraft(withRules(draft, suggested))}
        />
      </div>
      {approval && (
        <div className="fld" style={{ marginTop: 12 }}>
          <label htmlFor={noteId}>Note for the approver (optional)</label>
          <textarea
            id={noteId}
            className="ta"
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
      )}
      <Problems messages={problems} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
