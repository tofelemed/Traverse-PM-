import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { approveVersion, withdrawApproval } from "../../api/models";
import type { ModelDetail, VersionDetail } from "../../api/types";
import { formatDateTime, formatLimit } from "../../app/format";
import { useAnnounce } from "../../app/liveContext";
import { useCan } from "../../app/permissions";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { KeyValues, Panel, Pill } from "../../components/ui";
import { alertRules, draftFromModel } from "./builderModel";
import { changedLimits } from "./modelsModel";

/**
 * The second engineer's approval: of a version and the limits it is to be deployed with, or
 * of new limits for the version in service. Shown while it waits, and afterwards as the
 * record of what was approved.
 */
export function ApprovalPanel({ model, version }: { model: ModelDetail; version: VersionDetail }) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const can = useCan();
  const [asking, setAsking] = useState<"approve" | "withdraw" | null>(null);
  const approval = version.approval;
  if (!approval) {
    if (!model.approval_required || version.status !== "Validated") return null;
    return (
      <Panel title="Approval">
        <p>
          A second model engineer must approve v{version.version} before it is deployed. Request it
          in step 6 of the builder.
        </p>
      </Panel>
    );
  }
  const { di, sensors } = approval.rules;
  const live = version.status === "Deployed" || version.status === "Paused";
  const pending = !approval.approved_at && (live || version.status === "Validated");
  const name = `${model.asset_code} / ${model.name} version ${version.version}`;

  async function approve(note: string) {
    await approveVersion(version.id, approval!.requested_at, note);
    announce(live ? `New limits of ${name} are in force` : `${name} approved`);
    await refresh();
  }

  async function withdraw() {
    await withdrawApproval(version.id);
    announce(`Request for ${name} withdrawn`);
    await refresh();
  }

  function refresh() {
    return client.invalidateQueries({
      predicate: (q) => ["models", "alerts", "assets"].includes(String(q.queryKey[0])),
    });
  }

  return (
    <Panel
      title={
        live && pending ? "New alert limits" : `Approval of v${version.version} and its limits`
      }
      actions={
        <Pill tone={approval.approved_at ? "info" : "warning"}>
          {approval.approved_at ? "Approved" : "Awaiting approval"}
        </Pill>
      }
    >
      <KeyValues
        cols={2}
        rows={[
          [
            "Deviation Index",
            `Warning ${formatLimit(di.warning)} %, alert ${formatLimit(di.alert)} %${
              di.persistence_n ? `, ${di.persistence_n} of ${di.persistence_m} cycles` : ""
            }`,
          ],
          [
            "Sensor |z| rules",
            sensors.length
              ? sensors
                  .map((r) => `${r.tag} ${formatLimit(r.warning)} and ${formatLimit(r.alert)}`)
                  .join(", ")
              : "None",
          ],
          [
            "Requested",
            signature(approval.requested_by, approval.requested_at) +
              (approval.note ? `: ${approval.note}` : ""),
          ],
          ...(approval.approved_at
            ? ([
                [
                  "Approved",
                  signature(approval.approved_by, approval.approved_at) +
                    (approval.approval_note ? `: ${approval.approval_note}` : ""),
                ],
              ] as [string, string][])
            : []),
        ]}
      />
      {live && pending && <ChangedLimits model={model} version={version} />}
      {pending && approval.cannot_approve && <p className="sec">{approval.cannot_approve}.</p>}
      {pending && can("models") && (
        <div className="builder-buttons" style={{ marginTop: 12 }}>
          <button type="button" className="btn btn-s" onClick={() => setAsking("withdraw")}>
            {approval.cannot_approve ? "Withdraw request" : "Decline"}
          </button>
          {!approval.cannot_approve && (
            <button type="button" className="btn btn-p" onClick={() => setAsking("approve")}>
              {live ? "Approve limits" : `Approve v${version.version}`}
            </button>
          )}
        </div>
      )}
      <ConfirmDialog
        open={asking === "withdraw"}
        onOpenChange={(open) => setAsking(open ? "withdraw" : null)}
        title={`${approval.cannot_approve ? "Withdraw" : "Decline"} the request for ${name}?`}
        consequence={
          live ? "The present limits stay in force." : "Deploying it needs a new request."
        }
        confirmLabel={approval.cannot_approve ? "Withdraw request" : "Decline"}
        onConfirm={withdraw}
      />
      <ConfirmDialog
        open={asking === "approve"}
        onOpenChange={(open) => setAsking(open ? "approve" : null)}
        title={live ? `Approve the new limits of ${name}?` : `Approve ${name}?`}
        consequence={
          live
            ? "The new limits are in force from the next scoring cycle."
            : "You confirm that you reviewed the training periods, the validation report and the limits. Approving does not deploy the version."
        }
        confirmLabel="Approve"
        reasonLabel="Note"
        reasonOptional
        onConfirm={approve}
      />
    </Panel>
  );
}

/** The requested limits that differ from those in force. */
function ChangedLimits({ model, version }: { model: ModelDetail; version: VersionDetail }) {
  const rows = changedLimits(
    alertRules(draftFromModel({ ...model, versions: [version] })),
    version.approval!.rules,
  );
  return (
    <table className="tb" style={{ marginTop: 12 }}>
      <caption className="sr">Limits that change</caption>
      <thead>
        <tr>
          <th scope="col">Limit that changes</th>
          <th scope="col">In force</th>
          <th scope="col">Requested</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <td>{r.name}</td>
            <td>{r.before}</td>
            <td>{r.after}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function signature(name: string | null, at: string): string {
  return `${name ?? "Command line"}, ${formatDateTime(new Date(at))}`;
}
