import type { FailureMode } from "../../api/diagnostics";
import { DIRECTION, NEED } from "../diagnostics/diagnosticsModel";

/** The symptoms and the recommended tasks of a failure mode. */
export function ModeContent({
  mode,
  roleName,
}: {
  mode: FailureMode;
  roleName: (code: string) => string;
}) {
  const needs = mode.symptoms.some((s) => s.need !== "usual");
  return (
    <div className="half">
      <table className="tb" aria-label={`Symptoms of ${mode.name}`}>
        <thead>
          <tr>
            <th>Symptom (role)</th>
            <th>Direction</th>
            <th className="num">Weight</th>
            {needs && <th>If not measured</th>}
          </tr>
        </thead>
        <tbody>
          {mode.symptoms.map((s) => (
            <tr key={s.role}>
              <td className="wn">{roleName(s.role)}</td>
              <td>{DIRECTION[s.direction]}</td>
              <td className="num">{s.weight}</td>
              {needs && <td>{NEED[s.need]}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      <table className="tb" aria-label={`Recommended tasks for ${mode.name}`}>
        <thead>
          <tr>
            <th>Recommended task</th>
            <th>By</th>
            <th>Needs</th>
            <th className="num">Hours</th>
          </tr>
        </thead>
        <tbody>
          {mode.tasks.map((t, i) => (
            <tr key={i}>
              <td className="wn">
                {t.description} <span className="meta whole">{t.parts && `Parts: ${t.parts}`}</span>
              </td>
              <td>{t.by ?? "—"}</td>
              <td>{t.needs ?? "—"}</td>
              <td className="num">{t.hours ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
