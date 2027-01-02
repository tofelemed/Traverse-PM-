import { Link } from "react-router-dom";

import { useModels } from "../../app/data";
import { formatDateTime } from "../../app/format";
import { useCan } from "../../app/permissions";
import { Empty, HowTo, PageHeader, Panel, Pill, RecordLink } from "../../components/ui";
import { useStandardContent, waitingContent } from "../setup/standardContentModel";
import { ReviewsPanel } from "./Reviews";
import { type Step, type Waiting, waiting } from "./queueModel";
import { known } from "../../components/readState";
import { unread } from "../../components/unread";
import { algorithmName } from "./algorithmName";

/** What waits for a model engineer: versions to approve or deploy, and requests to answer. */
export function QueuePage() {
  const models = useModels();
  const rows = waiting(models.data ?? []);
  return (
    <>
      <PageHeader
        title="Reviews and approvals"
        actions={
          <HowTo title="How approval works">
            A second model engineer approves a validated version before it is deployed, and new
            limits for one in service. Until then a version runs in shadow, without alerts.
          </HowTo>
        }
      />
      <Panel title={`Versions and limits (${known(models, rows.length)})`}>
        {!models.data ? (
          unread([models], 3)
        ) : rows.length === 0 ? (
          <Empty>Nothing waits for a decision.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Next step</th>
                  <th>Model</th>
                  <th>Algorithm</th>
                  <th>In service now</th>
                  <th>Since</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <Row key={`${row.version.id}-${row.step}`} row={row} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      <ReviewsPanel every />
      <StandardContentHint />
    </>
  );
}

/** After an upgrade: failure modes and templates of the release that nobody decided on. */
function StandardContentHint() {
  const content = useStandardContent(useCan()("failure_modes"));
  const n = waitingContent(content.data?.items ?? []).length;
  if (n === 0) return null;
  return (
    <Panel title={`Standard content (${n})`}>
      <p className="s13" style={{ margin: 0 }}>
        Release {content.data!.release} has {n} {n === 1 ? "item" : "items"} to decide on: failure
        modes and model templates. <Link to="/setup/types?tab=standard">Open Standard content</Link>
      </p>
    </Panel>
  );
}

const STEP: Record<Step, { label: string; tone: "warning" | "info" | "neutral" }> = {
  limits: { label: "Approve new limits", tone: "warning" },
  requested: { label: "Approve", tone: "warning" },
  approved: { label: "Deploy: approved", tone: "info" },
  none: { label: "Request approval", tone: "neutral" },
};

function Row({ row: { model: m, version, step, request } }: { row: Waiting }) {
  const when = request?.at ?? version.status_changed_at ?? version.created_at;
  return (
    <tr>
      <td>
        {request?.own ? (
          <Pill tone="neutral">
            {step === "limits" ? "New limits requested" : "Approval requested"}
          </Pill>
        ) : (
          <Pill tone={STEP[step].tone}>{STEP[step].label}</Pill>
        )}
      </td>
      <td>
        <RecordLink to={`/models/${m.id}/versions/${version.version}`}>
          {m.asset_code} / {m.name} v{version.version}
        </RecordLink>
      </td>
      <td>{algorithmName(version.algorithm)}</td>
      <td>{m.in_service ? `v${m.in_service.version}` : <span className="sec">None</span>}</td>
      <td>{formatDateTime(new Date(when))}</td>
    </tr>
  );
}
