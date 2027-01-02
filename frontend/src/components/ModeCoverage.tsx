import { useQuery } from "@tanstack/react-query";

import { fetchCoverage, type Coverage } from "../api/diagnostics";
import { shortTag } from "../app/words";
import { HowTo, Panel, Pill } from "./ui";
import { unread } from "./unread";

const DETECTION = {
  confirmed: { label: "Can be confirmed", tone: "neutral" },
  possible: { label: "Possible only", tone: "warning" },
  none: { label: "Not detected", tone: "unknown" },
} as const;

/** The sensor that would help: one already on the equipment is named with its tag. */
function missing(rows: Coverage["modes"][number]["not_measured"]): string {
  return rows
    .map((r) => (r.source_name ? `${r.name} (${shortTag(r.source_name)} not used)` : r.name))
    .join(", ");
}

/** Which failure modes the chosen sensors can detect, by the rule the diagnosis applies. */
export function ModeCoverage({ asset, tagIds }: { asset: string; tagIds: readonly number[] }) {
  const ids = [...tagIds].sort((a, b) => a - b);
  const coverage = useQuery({
    queryKey: ["library", "coverage", asset, ids],
    queryFn: ({ signal }) => fetchCoverage(asset, ids, signal),
    placeholderData: (previous, query) => (query?.queryKey[2] === asset ? previous : undefined),
  });
  const modes = coverage.data?.modes ?? [];
  const gaps = modes.some((m) => m.not_measured.length || m.extras.length);
  const alike = modes.some((m) => m.same_as.length);
  if (coverage.data && !modes.length) return null;
  return (
    <Panel
      title="Failure modes these sensors can detect"
      actions={
        <HowTo title="How detection is rated">
          A failure mode can be confirmed when sensors measure at least half the weight of its
          symptoms. With less, it is named as possible only.
        </HowTo>
      }
    >
      {!coverage.data ? (
        unread([coverage], 4)
      ) : (
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th scope="col">Failure mode</th>
                <th scope="col">Detection</th>
                {gaps && <th scope="col">Symptoms not measured</th>}
                {alike && <th scope="col">Cannot be told apart from</th>}
              </tr>
            </thead>
            <tbody>
              {modes.map((m) => (
                <tr key={m.mode_id}>
                  <td>{m.name}</td>
                  <td>
                    <Pill tone={DETECTION[m.detection].tone}>{DETECTION[m.detection].label}</Pill>
                  </td>
                  {gaps && (
                    <td className="wn">
                      {missing(m.not_measured) || (!m.extras.length && "—")}
                      {m.extras.length > 0 && (
                        <div className="meta">Optional: {missing(m.extras)}</div>
                      )}
                    </td>
                  )}
                  {alike && <td className="wn">{m.same_as.join(", ") || "—"}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
