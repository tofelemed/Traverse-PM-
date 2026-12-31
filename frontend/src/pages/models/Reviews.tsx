import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { errorMessages } from "../../api/client";
import { type ModelReview, fetchReviews, requestReview, resolveReview } from "../../api/models";
import { formatDateTime } from "../../app/format";
import { useMe } from "../../app/session";
import { Dialog, Panel, Problems } from "../../components/ui";
import { isModelEngineer } from "../admin/adminModel";

const SOURCE: Record<ModelReview["source"], string> = {
  case: "Case outcome",
  alert: "Alert shelved: operating condition not in training",
  user: "Asked for by hand",
  drift: "Daily check: the model no longer fits the equipment",
};

/** What each request asks for (PHI-001 §13.2). */
const ACTION: Record<ModelReview["action"], string> = {
  limits: "Review the alert limits and training coverage",
  retrain: "Add the condition to training and retrain",
  dq_rules: "Tune the data-quality rules",
};

/** Analysts and model engineers may ask for a review (alert actions in the role matrix). */
function canRequest(roles: readonly { role: string }[] | undefined): boolean {
  return !!roles?.some((r) => ["analyst", "model_engineer", "administrator"].includes(r.role));
}

function useInvalidate() {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ["model-reviews"] }),
      client.invalidateQueries({ queryKey: ["models"] }),
    ]);
}

/** "Request review": ask the model engineers to review the limits or retrain (UC-09 3a). */
export function RequestReviewButton({ modelId, asset }: { modelId: number; asset: string }) {
  const me = useMe();
  const [open, setOpen] = useState(false);
  if (!canRequest(me.data?.roles)) return null;
  return (
    <>
      <button className="btn btn-s" type="button" onClick={() => setOpen(true)}>
        Request review
      </button>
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
  const send = useMutation({
    mutationFn: () => requestReview(modelId, reason.trim(), action),
    onSuccess: async () => {
      await invalidate();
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
          placeholder="For example: the pump now runs at reduced flow at night, which training did not include"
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
  const open = items.filter((r) => !r.resolved_at).length;
  return (
    <Panel
      title={sensors ? "Sensor review requests" : "Review requests"}
      actions={
        <label className="chk s13">
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
          <span>Show closed requests</span>
        </label>
      }
    >
      {reviews.isError ? (
        <Problems messages={errorMessages(reviews.error)} />
      ) : items.length === 0 ? (
        <p className="sec s13">
          {all
            ? `No review requests for this ${modelId === undefined ? "plant" : "model"}.`
            : "No open review requests."}
        </p>
      ) : (
        <>
          {open > 0 && (
            <p className="s13" style={{ marginTop: 0 }}>
              {open === 1 ? "One request is open" : `${open} requests are open`}.{" "}
              {every
                ? "Deploying a new version closes the requests of its model; saving data-quality rules closes those of the sensors they cover."
                : sensors
                  ? "Saving data-quality rules that cover a sensor closes its requests."
                  : "Deploying a new version closes them all."}
            </p>
          )}
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Requested</th>
                  {sensors && <th>Sensor</th>}
                  {every && <th>Model or sensor</th>}
                  <th>What to do</th>
                  <th>Why</th>
                  <th>Reason</th>
                  <th>Status</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.id}>
                    <td>
                      {formatDateTime(new Date(r.requested_at))}
                      {r.requested_by && <div className="meta">{r.requested_by}</div>}
                    </td>
                    {sensors && (
                      <td className="mono">
                        {r.tag}
                        <div className="meta">{r.asset_code}</div>
                      </td>
                    )}
                    {every && (
                      <td className="mono">
                        {r.model_id === null ? (
                          <Link to="/sensors?tab=rules">{r.tag}</Link>
                        ) : (
                          <Link to={`/models?q=${encodeURIComponent(r.asset_code)}`}>
                            {r.asset_code} / {r.model_name}
                          </Link>
                        )}
                        {r.model_id === null && <div className="meta">{r.asset_code}</div>}
                      </td>
                    )}
                    <td style={{ whiteSpace: "normal" }}>{ACTION[r.action]}</td>
                    <td>
                      {SOURCE[r.source]}
                      {r.case_id !== null && (
                        <div>
                          <Link
                            to={`/cases/${r.case_id}`}
                          >{`C-${String(r.case_id).padStart(4, "0")}`}</Link>
                        </div>
                      )}
                      {r.alert_id !== null && (
                        <div>
                          <Link to={`/alerts?alert=${r.alert_id}`}>{`A-${r.alert_id}`}</Link>
                        </div>
                      )}
                    </td>
                    <td style={{ whiteSpace: "normal", maxWidth: 360 }}>{r.reason}</td>
                    <td>
                      {r.resolved_at ? (
                        <>
                          Closed {formatDateTime(new Date(r.resolved_at))}
                          <div className="meta">{r.resolution}</div>
                        </>
                      ) : (
                        <span className="pill p-warning">
                          <span className="d" />
                          Open
                        </span>
                      )}
                    </td>
                    <td>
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
        </>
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
          placeholder="For example: warning limit raised from 15 % to 18 %; or reviewed, no change needed"
        />
        {tried && !note.trim() && <span className="err">Say what was done.</span>}
      </div>
      <Problems messages={resolve.isError ? errorMessages(resolve.error) : []} />
    </Dialog>
  );
}
