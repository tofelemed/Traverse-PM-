import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type ModelReview, fetchReviews, requestReview, resolveReview } from "../../api/models";
import { formatDate } from "../../app/format";
import { useAnnounce } from "../../app/liveContext";
import { useCan } from "../../app/permissions";
import { useMe } from "../../app/session";
import { RowMenu } from "../../components/RowMenu";
import { Dialog, Panel, Problems, RecordLink } from "../../components/ui";
import { unread } from "../../components/unread";
import { isModelEngineer } from "../admin/adminModel";

const SOURCE: Record<ModelReview["source"], string> = {
  case: "Case",
  alert: "Alert",
  user: "User",
  drift: "Daily model check",
  maintenance: "Maintenance",
};

/** What each request asks for (PHI-001 §13.2). */
const ACTION: Record<ModelReview["action"], string> = {
  limits: "Review alert limits",
  retrain: "Retrain",
  dq_rules: "Tune data-quality rules",
  library: "Add a failure mode",
};

function useInvalidate() {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ["model-reviews"] }),
      client.invalidateQueries({ queryKey: ["models"] }),
    ]);
}

/** "Request review": ask the model engineers to review the limits or retrain (UC-09 3a). */
export function RequestReviewMenu({ modelId, asset }: { modelId: number; asset: string }) {
  const can = useCan();
  const [open, setOpen] = useState(false);
  if (!can("alert_actions")) return null;
  return (
    <>
      <RowMenu
        of={asset}
        actions={[{ label: "Request a model review", onSelect: () => setOpen(true) }]}
      />
      {open && <RequestDialog modelId={modelId} asset={asset} onClose={() => setOpen(false)} />}
    </>
  );
}

function RequestDialog({
  modelId,
  asset,
  onClose,
}: {
  modelId: number;
  asset: string;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [action, setAction] = useState<"limits" | "retrain">("limits");
  const [tried, setTried] = useState(false);
  const invalidate = useInvalidate();
  const announce = useAnnounce();
  const send = useMutation({
    mutationFn: () => requestReview(modelId, reason.trim(), action),
    onSuccess: async () => {
      await invalidate();
      announce(`Review of the ${asset} model requested`);
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Request a review of the ${asset} model`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={send.isPending}
            onClick={() => {
              setTried(true);
              if (reason.trim()) send.mutate();
            }}
          >
            Send request
          </button>
        </>
      }
    >
      <p className="sec s13">
        The request stays open until a new version is deployed or a model engineer closes it with a
        note.
      </p>
      <div className="fld">
        <label htmlFor="rv-a">What to do</label>
        <select
          id="rv-a"
          className="sl"
          value={action}
          onChange={(e) => setAction(e.target.value as "limits" | "retrain")}
        >
          <option value="limits">{ACTION.limits}</option>
          <option value="retrain">{ACTION.retrain}</option>
        </select>
      </div>
      <div className="fld">
        <label htmlFor="rv-r">Reason (required)</label>
        <textarea
          id="rv-r"
          className="ta"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="For example: reduced flow at night, not in training"
        />
        {tried && !reason.trim() && <span className="err">Enter a reason.</span>}
      </div>
      <Problems messages={send.isError ? errorMessages(send.error) : []} />
    </Dialog>
  );
}

/**
 * Review requests, open first, with "Close request" for model engineers: a model's, every
 * sensor's data-quality request (without `modelId`), or `every` request in the plant.
 */
export function ReviewsPanel({ modelId, every = false }: { modelId?: number; every?: boolean }) {
  const me = useMe();
  const [all, setAll] = useState(false);
  const [closing, setClosing] = useState<ModelReview | null>(null);
  const sensors = modelId === undefined && !every;
  const reviews = useQuery({
    queryKey: ["model-reviews", modelId ?? (every ? "every" : "sensors"), all],
    queryFn: ({ signal }) => fetchReviews(modelId ?? null, !all, signal, sensors),
  });
  const engineer = isModelEngineer(me.data);
  const items = reviews.data ?? [];
  return (
    <Panel
      title={sensors ? "Sensor review requests" : "Review requests"}
      actions={
        <label className="chk">
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
          <span>Show closed requests</span>
        </label>
      }
    >
      {!reviews.data ? (
        unread([reviews], 3)
      ) : items.length === 0 ? (
        <p className="sec s13">
          {all
            ? `No review requests for this ${modelId === undefined ? "plant" : "model"}.`
            : "No open review requests."}
        </p>
      ) : (
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                {sensors && <th>Sensor</th>}
                {every && <th>Model or sensor</th>}
                <th>What to do</th>
                <th>Reason</th>
                <th>From</th>
                <th>Requested</th>
                {all && <th>Closed</th>}
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.id}>
                  {sensors && <td title={r.asset_code}>{r.tag}</td>}
                  {every && (
                    <td>
                      {r.model_id === null ? (
                        <RecordLink to="/sensors?tab=rules">{r.tag}</RecordLink>
                      ) : (
                        <RecordLink to={`/models?q=${encodeURIComponent(r.asset_code)}`}>
                          {r.asset_code} / {r.model_name}
                        </RecordLink>
                      )}
                    </td>
                  )}
                  <td>{ACTION[r.action]}</td>
                  <td className="wn">{r.reason}</td>
                  <td>
                    {r.case_id !== null ? (
                      <RecordLink to={`/cases/${r.case_id}`}>
                        {`C-${String(r.case_id).padStart(4, "0")}`}
                      </RecordLink>
                    ) : r.alert_id !== null ? (
                      <RecordLink
                        to={`/alerts?alert=${r.alert_id}`}
                      >{`A-${r.alert_id}`}</RecordLink>
                    ) : (
                      (r.requested_by ?? SOURCE[r.source])
                    )}
                  </td>
                  <td>{formatDate(new Date(r.requested_at))}</td>
                  {all && (
                    <td className="wn">
                      {r.resolved_at
                        ? `${formatDate(new Date(r.resolved_at))}. ${r.resolution ?? ""}`
                        : "Open"}
                    </td>
                  )}
                  <td className="r">
                    {!r.resolved_at && engineer && (
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() => setClosing(r)}
                      >
                        Close request
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {closing && <ResolveDialog review={closing} onClose={() => setClosing(null)} />}
    </Panel>
  );
}

function ResolveDialog({ review, onClose }: { review: ModelReview; onClose: () => void }) {
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const invalidate = useInvalidate();
  const resolve = useMutation({
    mutationFn: () => resolveReview(review.id, note.trim()),
    onSuccess: async () => {
      await invalidate();
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Close the review request"
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={resolve.isPending}
            onClick={() => {
              setTried(true);
              if (note.trim()) resolve.mutate();
            }}
          >
            Close request
          </button>
        </>
      }
    >
      <p className="sec s13">{review.reason}</p>
      <div className="fld">
        <label htmlFor="rv-n">What was done (required)</label>
        <textarea
          id="rv-n"
          className="ta"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="For example: warning limit raised from 15 % to 18 %"
        />
        {tried && !note.trim() && <span className="err">Say what was done.</span>}
      </div>
      <Problems messages={resolve.isError ? errorMessages(resolve.error) : []} />
    </Dialog>
  );
}
