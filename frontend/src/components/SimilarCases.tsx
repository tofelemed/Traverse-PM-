import { useQuery } from "@tanstack/react-query";

import { fetchSimilarCases } from "../api/cases";
import { formatDate } from "../app/format";
import { ReadError } from "./Reads";
import { Panel, RecordLink } from "./ui";
import { useFirstRows } from "./useFirstRows";

const FIRST = 3;

/** Closed cases that found the same failure mode, with what was learned. Nothing when there are
 * none: the page is no different then. */
export function SimilarCases({ of }: { of: { case_id: number } | { asset_id: number } }) {
  const similar = useQuery({
    queryKey: ["cases", "similar", of],
    queryFn: ({ signal }) => fetchSimilarCases(of, signal),
  });
  const { shown, more } = useFirstRows(similar.data ?? [], FIRST);
  if (!shown.length) return <ReadError reads={[similar]} />;
  return (
    <Panel title="Similar past cases">
      <div className="tw">
        <table className="tb">
          <thead>
            <tr>
              <th>Case</th>
              <th>Equipment</th>
              <th>Closed</th>
              <th>Found</th>
              <th>Lesson</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((c) => (
              <tr key={c.id}>
                <td>
                  <RecordLink to={`/cases/${c.id}`}>{c.number}</RecordLink>
                </td>
                <td>{c.asset_code}</td>
                <td>{formatDate(new Date(c.closed_at))}</td>
                <td>{c.found}</td>
                <td className="w">{c.lessons ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {more}
    </Panel>
  );
}
