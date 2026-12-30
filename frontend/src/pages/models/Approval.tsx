import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { approveVersion } from "../../api/models";
import type { ModelDetail, VersionDetail } from "../../api/types";
import { formatDateTime, formatLimit } from "../../app/format";
import { useAnnounce } from "../../app/liveContext";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Panel, Pill } from "../../components/ui";

/**
 * The second engineer's approval of a version: the limits it is to be deployed with, who
 * asked and who approved. Shown while a Validated version waits for it, and afterwards as
 * the record of what was approved.
 */
export function ApprovalPanel({ model, version }: { model: ModelDetail; version: VersionDetail }) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const [approving, setApproving] = useState(false);
  const approval = version.approval;
  if (!approval) {
    if (!model.approval_required || version.status !== "Validated") return null;
    return (
      <Panel title="Approval">
        <p>
          A second model engineer approves v{version.version} and its alert limits before it is
          deployed. The approval is requested in step 6 of the builder.
        </p>
      </Panel>
    );
  }
  const { di, sensors } = approval.rules;

  async function approve(note: string) {
    await approveVersion(version.id, approval!.requested_at, note);
    announce(`${model.asset_code} / ${model.name} version ${version.version} approved`);
    await client.invalidateQueries({ queryKey: ["models"] });
  }

  return (
    <Panel title="Approval">
      <Pill tone={approval.approved_at ? "info" : "warning"}>
        {approval.approved_at ? "Approved" : "Awaiting approval"}
      </Pill>
      <table className="tb">
        <caption>Limits v{version.version} is deployed with</caption>
        <tbody>
          <tr>
            <th scope="row">Deviation Index</th>
            <td>
              warning {formatLimit(di.warning)} %, alert {formatLimit(di.alert)} %
              {di.persistence_n ? `, ${di.persistence_n} of ${di.persistence_m} cycles` : ""}
            </td>
          </tr>
          <tr>
            <th scope="row">Sensor |z| rules</th>
            <td>
              {sensors.length
                ? sensors
                    .map((r) => `${r.tag} ${formatLimit(r.warning)}/${formatLimit(r.alert)}`)
                    .join(", ")
                : "None"}
            </td>
          </tr>
          <tr>
            <th scope="row">Requested</th>
            <td>
              {signature(approval.requested_by, approval.requested_at)}
              {approval.note && `: ${approval.note}`}
            </td>
          </tr>
          {approval.approved_at && (
            <tr>
              <th scope="row">Approved</th>
              <td>
                {signature(approval.approved_by, approval.approved_at)}
                {approval.approval_note && `: ${approval.approval_note}`}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {version.status === "Validated" &&
        !approval.approved_at &&
        (approval.cannot_approve ? (
          <p className="sec">{approval.cannot_approve}.</p>
        ) : (
          <div className="builder-buttons">
            <button type="button" className="btn btn-p" onClick={() => setApproving(true)}>
              Approve v{version.version}
            </button>
          </div>
        ))}
      <ConfirmDialog
        open={approving}
        onOpenChange={setApproving}
        title={`Approve ${model.asset_code} / ${model.name} version ${version.version}?`}
        consequence="You confirm that you have reviewed the training periods, the validation report and the limits. The version can then be deployed with these limits; approving does not deploy it."
        confirmLabel="Approve"
        reasonLabel="Note"
        reasonOptional
        onConfirm={approve}
      />
    </Panel>
  );
}

function signature(name: string | null, at: string): string {
  return `${name ?? "Command line"}, ${formatDateTime(new Date(at))}`;
}
