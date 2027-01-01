import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { reportFailure } from "../../api/cases";
import { errorMessages } from "../../api/client";
import { fromZoneInput, nameBeside } from "../../app/format";
import { useScope } from "../../app/scope";
import { timeZoneLabel } from "../../app/timeRange";
import { Dialog, Problems } from "../../components/ui";

/** A failure that no alert announced: without it, the figures know only the ones foreseen. */
export function ReportFailureDialog({ onClose }: { onClose: () => void }) {
  const { equipment } = useScope();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [asset, setAsset] = useState("");
  const [at, setAt] = useState("");
  const [title, setTitle] = useState("");
  const [tried, setTried] = useState(false);
  const report = useMutation({
    mutationFn: () => reportFailure(asset, fromZoneInput(at).toISOString(), title.trim() || null),
    onSuccess: (made) => {
      void client.invalidateQueries({ queryKey: ["cases"] });
      onClose();
      void navigate(`/cases/${made.id}`);
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Report a failure"
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={report.isPending}
            onClick={() => {
              setTried(true);
              if (asset && at) report.mutate();
            }}
          >
            Create case
          </button>
        </>
      }
    >
      <p className="sec s13">For a failure that no alert announced.</p>
      <div className="fld">
        <label htmlFor="rf-e">Equipment (required)</label>
        <select id="rf-e" className="sl" value={asset} onChange={(e) => setAsset(e.target.value)}>
          <option value="">Select the equipment</option>
          {equipment.map((a) => (
            <option key={a.id} value={a.code}>
              {a.code} {nameBeside(a.code, a.name)}
            </option>
          ))}
        </select>
        {tried && !asset && <span className="err">Select the equipment that failed.</span>}
      </div>
      <div className="fld">
        <label htmlFor="rf-t">Failed at (required)</label>
        <input
          id="rf-t"
          className="in"
          type="datetime-local"
          value={at}
          onChange={(e) => setAt(e.target.value)}
        />
        {tried && !at ? (
          <span className="err">Enter when it failed.</span>
        ) : (
          <span className="meta">Time in {timeZoneLabel()}</span>
        )}
      </div>
      <div className="fld">
        <label htmlFor="rf-n">What happened</label>
        <input
          id="rf-n"
          className="in"
          maxLength={200}
          placeholder="For example seal burst at start-up"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </div>
      <Problems messages={report.isError ? errorMessages(report.error) : []} />
    </Dialog>
  );
}
