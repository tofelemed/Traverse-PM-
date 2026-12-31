import type { HistoryReport } from "../../api/registry";
import { formatDateTime } from "../../app/format";
import { REJECT_REASONS } from "../registry/registryModel";
import { toLoad } from "./historyJob";

const stamp = (iso: string) => formatDateTime(new Date(iso));

export function ReportTable({
  report,
  overwrite = false,
}: {
  report: HistoryReport;
  overwrite?: boolean;
}) {
  const rejected = Object.entries(report.rejected_by_reason ?? {});
  const unmapped = Object.entries(report.unmapped_tags ?? {});
  return (
    <>
      <dl className="kvs">
        <dt>Rows read</dt>
        <dd>{report.rows_read.toLocaleString()}</dd>
        <dt>Tags found</dt>
        <dd>{report.tags_found}</dd>
        <dt>Time span</dt>
        <dd>
          {report.first_ts && report.last_ts
            ? `${stamp(report.first_ts)} to ${stamp(report.last_ts)}`
            : "n/a"}
        </dd>
        <dt>{report.preview ? "Would load" : "Loaded"}</dt>
        <dd>{(report.preview ? toLoad(report, overwrite) : report.loaded).toLocaleString()}</dd>
        <dt>Already stored</dt>
        <dd>{report.overlap.toLocaleString()}</dd>
        <dt>Rejected</dt>
        <dd>{report.rejected.toLocaleString()}</dd>
      </dl>
      {rejected.length > 0 && (
        <div className="notice" style={{ borderLeftColor: "var(--traverse-status-warning-fg)" }}>
          {rejected.map(([k, n]) => (
            <div key={k}>
              {REJECT_REASONS[k] ?? k}: {n.toLocaleString()} rows
            </div>
          ))}
          {unmapped.length > 0 && (
            <div>
              Not registered:{" "}
              {unmapped
                .slice(0, 5)
                .map(([t, n]) => `${t} (${n})`)
                .join(", ")}
              {unmapped.length > 5 ? ` and ${unmapped.length - 5} more` : ""}. If the file names
              these tags differently from the registry, add the names as aliases in an import
              profile; otherwise register the tags in Tags and mapping.
            </div>
          )}
        </div>
      )}
      {(report.compression ?? []).length > 0 && (
        <div
          className="notice"
          role="note"
          style={{ borderLeftColor: "var(--traverse-status-warning-fg)" }}
        >
          <b>These tags look exported with historian compression:</b>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {report.compression!.map((c) => (
              <li key={c.tag}>
                <span className="mono">{c.tag}</span>: {Math.round(c.repeat_share * 100)} % of
                values repeat the previous one, longest run {c.longest_run.toLocaleString()}
              </li>
            ))}
          </ul>
          Compression flattens small movements, so training learns too little noise and the flatline
          rule can trip on normal data. Export interpolated 1-minute values instead.
        </div>
      )}
    </>
  );
}
