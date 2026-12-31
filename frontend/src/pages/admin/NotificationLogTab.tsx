import { sentence } from "../../app/sentence";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { type Delivery, fetchDeliveries, sendTestEmail } from "../../api/notifications";
import { formatDateTime, formatIso } from "../../app/format";
import { useAnnounce } from "../../app/liveContext";
import { Skeleton } from "../../components/Skeleton";
import { Problems } from "../registry/common";
import { FilterSelect, FilterBar, Count } from "../../components/filters";
import { Empty, Panel } from "../../components/ui";

const STATUSES: Delivery["status"][] = ["pending", "sent", "failed", "held", "summarised"];

/** The delivery log (plan 8.5, administrators): every notification with its recipient,
 * state, attempts and last error, and a test e-mail through the relay. */
export function NotificationLogTab() {
  const [status, setStatus] = useState<Delivery["status"] | "">("");
  const log = useQuery({
    queryKey: ["notifications", "log", status],
    queryFn: ({ signal }) => fetchDeliveries(status || null, signal),
    refetchInterval: 30_000,
  });
  return (
    <>
      <Panel>
        <FilterBar end={<Count shown={log.data?.length ?? 0} what="e-mails" />}>
          <FilterSelect
            label="Status"
            value={status}
            options={STATUSES.map((v) => ({ value: v, label: sentence(v) }))}
            onChange={(v) => setStatus(v as Delivery["status"] | "")}
          />
        </FilterBar>
        {log.isPending ? (
          <Skeleton rows={4} />
        ) : log.isError ? (
          <p role="alert">The log could not be loaded: {log.error.message}</p>
        ) : log.data.length === 0 ? (
          <Empty>No notification yet.</Empty>
        ) : (
          <table className="tb">
            <caption className="sr">Notifications, newest first</caption>
            <thead>
              <tr>
                <th scope="col">Queued</th>
                <th scope="col">To</th>
                <th scope="col">Subject</th>
                <th scope="col">Status</th>
                <th scope="col" className="num">
                  Attempts
                </th>
                <th scope="col">Sent or next try</th>
                <th scope="col">Last error</th>
              </tr>
            </thead>
            <tbody>
              {log.data.map((d) => (
                <tr key={d.id}>
                  <td title={formatIso(new Date(d.created_at))}>
                    {formatDateTime(new Date(d.created_at))}
                  </td>
                  <td>{d.recipient}</td>
                  <td>{d.subject}</td>
                  <td className={d.status === "failed" ? "overdue" : undefined}>
                    {sentence(d.status)}
                    {d.summary_id ? ` (in summary ${d.summary_id})` : ""}
                  </td>
                  <td className="num">{d.attempts}</td>
                  <td>
                    {d.sent_at
                      ? formatDateTime(new Date(d.sent_at))
                      : d.next_attempt_at
                        ? `Next ${formatDateTime(new Date(d.next_attempt_at))}`
                        : "—"}
                  </td>
                  <td className="wn">{d.last_error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <TestEmail />
    </>
  );
}

function TestEmail() {
  const announce = useAnnounce();
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  return (
    <Panel title="Test the e-mail relay">
      <form
        className="fline"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          setDone(null);
          try {
            await sendTestEmail(to.trim());
            setDone(`Sent to ${to.trim()}.`);
            announce("Test e-mail sent");
          } catch (caught) {
            setError(caught);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label className="fld">
          <span>To</span>
          <input
            className="in"
            type="email"
            value={to}
            required
            onChange={(e) => setTo(e.target.value)}
          />
        </label>
        <button type="submit" className="btn btn-s" disabled={busy || !to.trim()}>
          Send test e-mail
        </button>
        {done && (
          <span role="status" className="sec">
            {done}
          </span>
        )}
      </form>
      <Problems error={error} />
    </Panel>
  );
}
