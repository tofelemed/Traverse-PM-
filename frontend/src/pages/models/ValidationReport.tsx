import type { ValidationReport } from "./builderModel";
import { KeyValues } from "../../components/ui";

const pct = (share: number) => `${(share * 100).toFixed(1)} %`;

/**
 * FR-MOD-06, UCS §6.4: what the validation period showed and the limits it suggests, in the
 * wizard after training and on the version page later.
 */
export function ValidationReportTable({
  report,
  limitsSet = false,
}: {
  report: ValidationReport;
  /** The version is or was in service: its own limits were set, so the proposed are history. */
  limitsSet?: boolean;
}) {
  const p = report.di_percentiles;
  const sensors = Object.entries(report.sensors ?? {}).sort((a, b) => b[1].nrmse - a[1].nrmse);
  return (
    <>
      <KeyValues
        cols={2}
        rows={[
          ["Cycles scored", report.cycles.toLocaleString("en-GB")],
          [
            "Deviation Index",
            `P50 ${p.P50.toFixed(1)}, P95 ${p.P95.toFixed(1)}, P99 ${p.P99.toFixed(1)}, P99.9 ${p["P99.9"].toFixed(1)} %`,
          ],
          [
            "Outside the model's envelope",
            report.outside_envelope === null
              ? "Not measured by this algorithm"
              : `${pct(report.outside_envelope)} of cycles`,
          ],
          [
            "Proposed limits",
            `DI ${report.proposed.di_warning} and ${report.proposed.di_alert} %, sensor |z| ${report.proposed.sensor_warning} and ${report.proposed.sensor_alert}`,
          ],
          [
            "False alerts at these limits",
            `${report.alerts_per_week.toLocaleString("en-GB")} per week${limitsSet ? ", before the limits were tuned" : ""}`,
          ],
        ]}
      />
      {report.warning && !limitsSet && (
        <p className="form-warning" role="status">
          {report.warning}
        </p>
      )}
      {sensors.length > 0 && (
        <details>
          <summary className="s13">Prediction error per sensor ({sensors.length})</summary>
          <table className="tb">
            <caption className="sr">Prediction error per sensor</caption>
            <thead>
              <tr>
                <th scope="col">Sensor</th>
                <th scope="col" className="num">
                  Normalised RMSE
                </th>
                <th scope="col" className="num">
                  Bias
                </th>
              </tr>
            </thead>
            <tbody>
              {sensors.map(([name, s]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td className="num">{pct(s.nrmse)}</td>
                  <td className="num">{s.bias.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </>
  );
}
