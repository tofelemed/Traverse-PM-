import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { type Retention, type RetentionItem, fetchRetention, saveRetention } from "../../api/admin";
import { errorMessages } from "../../api/client";
import { HowTo, PageHeader, Panel, Problems } from "../../components/ui";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { unread } from "../../components/unread";
import { readNumber } from "../../app/numbers";
import { formatDate, formatDateTime } from "../../app/format";

const YEAR = 365;
const DAY_MS = 86_400_000;
const stamp = (iso: string | null) => (iso ? formatDateTime(new Date(iso)) : "Not yet");

function size(bytes: number | null): string {
  if (bytes === null) return "In IoTDB";
  if (bytes < 0.1 * 1024 ** 3) return "<0.1 GB";
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

/** The period in the unit the screen shows it. */
function shown(item: RetentionItem, days: number): string {
  return item.unit === "years" ? String(Math.round((days / YEAR) * 10) / 10) : String(days);
}

function toDays(item: RetentionItem, value: string): number {
  if (value === shown(item, item.days)) return item.days; // 1000 days are shown as 2.7 years
  const n = readNumber(value) ?? NaN;
  return item.unit === "years" ? Math.round(n * YEAR) : Math.round(n);
}

function count(n: number, unit: string): string {
  return `${n} ${unit}${n === 1 ? "" : "s"}`;
}

function minText(item: RetentionItem): string {
  return item.unit === "years" && item.min_days >= YEAR
    ? count(Math.round((item.min_days / YEAR) * 10) / 10, "year")
    : `${item.min_days} days`;
}

function Form({ r }: { r: Retention }) {
  const client = useQueryClient();
  const [values, setValues] = useState<Record<string, string>>(
    Object.fromEntries(r.items.map((i) => [i.kind, shown(i, i.days)])),
  );
  const problems = r.items
    .filter((i) => {
      const v = values[i.kind] ?? "";
      return !(toDays(i, v) >= i.min_days); // also when it is not a number
    })
    .map((i) => `${i.label}: at least ${minText(i)}`);
  const days = Object.fromEntries(r.items.map((i) => [i.kind, toDays(i, values[i.kind] ?? "0")]));
  const changed = r.items.some((i) => days[i.kind] !== i.days);
  const save = useMutation({
    mutationFn: () => saveRetention(days),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["retention"] }),
  });
  const shorter = r.items.filter((i) => days[i.kind]! < i.days);
  const [asking, setAsking] = useState(false);
  const [now] = useState(() => Date.now());
  const oldest = (i: RetentionItem) => formatDate(new Date(now - days[i.kind]! * DAY_MS));
  return (
    <>
      <UnsavedChanges dirty={changed} />
      {asking && (
        <ConfirmDialog
          open
          onOpenChange={setAsking}
          title="Delete what is older?"
          consequence={shorter.map((i) => (
            <div key={i.kind}>
              {i.label} before {oldest(i)} will be deleted.
            </div>
          ))}
          confirmLabel="Save and delete"
          danger
          onConfirm={async () => {
            await save.mutateAsync();
          }}
        />
      )}
      <PageHeader
        title="Retention"
        actions={
          <>
            <HowTo title="Retention">
              The nightly clean-up removes what is older. Training periods of deployed models are
              always kept.
            </HowTo>
            <button
              className="btn btn-p"
              type="button"
              disabled={!changed || problems.length > 0 || save.isPending}
              onClick={() => (shorter.length ? setAsking(true) : save.mutate())}
            >
              Save
            </button>
          </>
        }
      />
      <section
        className="strip"
        style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}
        aria-label="Storage and clean-up"
      >
        <div>
          <span className="l">Application database</span>
          <span className="v">
            {(r.database_bytes / (r.database_bytes < 1024 ** 3 ? 1024 ** 2 : 1024 ** 3)).toFixed(
              r.database_bytes < 1024 ** 3 ? 0 : 1,
            )}
            <small>{r.database_bytes < 1024 ** 3 ? "MB" : "GB"}</small>
          </span>
        </div>
        <div>
          <span className="l">Raw samples kept</span>
          <span className="v">
            {r.raw_samples === null
              ? "n/a"
              : r.raw_samples >= 1e6
                ? (r.raw_samples / 1e6).toFixed(0)
                : r.raw_samples.toLocaleString()}
            {r.raw_samples !== null && r.raw_samples >= 1e6 && <small>million</small>}
          </span>
        </div>
        <div>
          <span className="l">Last clean-up</span>
          <span className="v">
            {stamp(r.last_run_at)}
            {r.last_removed !== null && (
              <small>removed {r.last_removed.toLocaleString()} rows</small>
            )}
          </span>
        </div>
        <div>
          <span className="l">Next clean-up</span>
          <span className="v">{stamp(r.next_run_at)}</span>
        </div>
      </section>
      <Panel title="Retention periods">
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th>Data</th>
                <th>Keep for</th>
                <th>Minimum</th>
                <th style={{ textAlign: "right" }}>Size now</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {r.items.map((i) => (
                <tr key={i.kind}>
                  <td>
                    <b>{i.label}</b>
                  </td>
                  <td>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                      <input
                        className="in num"
                        style={{ width: 72 }}
                        aria-label={`${i.label}, ${i.unit}`}
                        value={values[i.kind] ?? ""}
                        onChange={(e) => setValues({ ...values, [i.kind]: e.target.value })}
                      />
                      <span className="sec s13">{i.unit}</span>
                    </span>
                  </td>
                  <td className="sec">{minText(i)}</td>
                  <td className="num" style={{ textAlign: "right" }}>
                    {size(i.size_bytes)}
                  </td>
                  <td className="sec">{i.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Problems messages={problems} />
        <Problems messages={save.isError ? errorMessages(save.error) : []} />
      </Panel>
    </>
  );
}

export function RetentionPage() {
  const r = useQuery({ queryKey: ["retention"], queryFn: ({ signal }) => fetchRetention(signal) });
  if (!r.data) return unread([r]);
  return <Form key={JSON.stringify(r.data.items.map((i) => i.days))} r={r.data} />;
}
