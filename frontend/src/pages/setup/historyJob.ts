import { useQuery } from "@tanstack/react-query";

import { fetchJob } from "../../api/models";
import type { HistoryReport } from "../../api/registry";

/** A background job, asked for every second until it has ended. */
export function useJob(job: { job_id: number } | null) {
  return useQuery({
    queryKey: ["jobs", job?.job_id],
    queryFn: ({ signal }) => fetchJob(job!.job_id, signal),
    enabled: !!job,
    refetchInterval: (q) =>
      q.state.data && ["succeeded", "failed"].includes(q.state.data.status) ? false : 1000,
  });
}

/** What an import of a checked file will store: valid, new rows (or every valid row when
 * stored samples are replaced). */
export function toLoad(report: HistoryReport, overwrite: boolean): number {
  const valid = report.rows_read - report.rejected - report.duplicates;
  return Math.max(0, overwrite ? valid : valid - report.overlap);
}
