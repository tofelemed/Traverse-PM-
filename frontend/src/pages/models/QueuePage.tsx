import { Link } from "react-router-dom";

import type { ModelSummary } from "../../api/types";
import { useModels } from "../../app/data";
import { formatDateTime } from "../../app/format";
import { useCan } from "../../app/permissions";
import { Empty, HowTo, PageHeader, Panel, Pill, Problems } from "../../components/ui";
import { errorMessages } from "../../api/client";
import { useStandardContent, waitingContent } from "../setup/standardContentModel";
import { ReviewsPanel } from "./Reviews";
import { waiting } from "./queueModel";
import { algorithmName } from "./algorithmName";

/** What waits for a model engineer: versions to approve or deploy, and requests to answer. */
export function QueuePage() {
  const models = useModels();
  const rows = waiting(models.data ?? []);
  return (
    <>
      <PageHeader
        title="Reviews and approvals"
        sub="Versions that wait for a decision, and requests to review a model or a sensor"
        actions={
          <HowTo title="How approval works">
            A validated version is deployed after a second model engineer has approved it with its
            alert limits. While it waits it runs in shadow operation: it is scored on live data
            without raising alerts, so the approver sees what it would have done.
          </HowTo>
        }
      />
      <Panel title={`Versions not yet in service (${rows.length})`}>
        {models.isError ? (
          <Problems messages={errorMessages(models.error)} />
        ) : !models.data ? (
          <p className="sec s13">Loading…</p>
        ) : rows.length === 0 ? (
          <Empty>No version waits for a decision.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Next step</th>
                  <th>Model</th>
                  <th>Version</th>
                  <th>In service now</th>
                  <th>Validated</th>
                  <th className="r">Open</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ model: m, step }) => (
                  <Row key={m.id} m={m} step={step} />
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

const STEP = {
  requested: { label: "Approve", tone: "warning" },
  approved: { label: "Deploy: approved", tone: "info" },
  none: { label: "Request approval", tone: "neutral" },
} as const;

function Row({ m, step }: { m: ModelSummary; step: keyof typeof STEP }) {
  const when = m.latest.status_changed_at ?? m.latest.created_at;
  return (
    <tr>
      <td>
        <Pill tone={STEP[step].tone}>{STEP[step].label}</Pill>
      </td>
      <td className="mono">
        {m.asset_code} / {m.name}
      </td>
      <td>
        v{m.latest.version}, {algorithmName(m.latest.algorithm)}
      </td>
      <td>{m.in_service ? `v${m.in_service.version}` : <span className="sec">none</span>}</td>
      <td className="num">{formatDateTime(new Date(when))}</td>
      <td className="r">
        <Link className="btn btn-s btn-sm" to={`/models/${m.id}/versions/${m.latest.version}`}>
          Review v{m.latest.version}
        </Link>
      </td>
    </tr>
  );
}
