import { NumberInput } from "../../components/NumberInput";
import { type BuilderDraft, DEFAULT_SENSOR } from "./builderModel";

function NumberCell({
  label,
  value,
  onChange,
  step = 0.5,
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
  step?: number;
}) {
  return (
    <NumberInput
      className="in builder-number"
      aria-label={label}
      step={step}
      value={value}
      onChange={onChange}
    />
  );
}

/** The alert limits of a model: on the Deviation Index, and on the sensors with a rule. */
export function LimitFields({
  draft,
  setDraft,
}: {
  draft: BuilderDraft;
  setDraft: (draft: BuilderDraft) => void;
}) {
  const di = draft.di;
  const rules = new Map(draft.sensorRules.map((r) => [r.tag, r]));

  function setRule(tag: string, change: Partial<{ warning: number; alert: number }> | null) {
    const others = draft.sensorRules.filter((r) => r.tag !== tag);
    const current = rules.get(tag) ?? { tag, ...DEFAULT_SENSOR };
    setDraft({
      ...draft,
      sensorRules: change === null ? others : [...others, { ...current, ...change }],
    });
  }

  return (
    <>
      <div className="fg f4" style={{ marginBottom: 12 }}>
        <div className="fld">
          <span aria-hidden="true">Warning (%)</span>
          <NumberCell
            label="DI warning (%)"
            value={di.warning}
            onChange={(warning) => setDraft({ ...draft, di: { ...di, warning } })}
          />
        </div>
        <div className="fld">
          <span aria-hidden="true">Alert (%)</span>
          <NumberCell
            label="DI alert (%)"
            value={di.alert}
            onChange={(alert) => setDraft({ ...draft, di: { ...di, alert } })}
          />
        </div>
        <div className="fld">
          <span aria-hidden="true">Cycles over limit</span>
          <NumberCell
            label="Persistence n"
            step={1}
            value={di.n}
            onChange={(n) => setDraft({ ...draft, di: { ...di, n } })}
          />
        </div>
        <div className="fld">
          <span aria-hidden="true">Of the last</span>
          <NumberCell
            label="Persistence m"
            step={1}
            value={di.m}
            onChange={(m) => setDraft({ ...draft, di: { ...di, m } })}
          />
        </div>
      </div>
      <table className="tb">
        <caption>Sensor |z| rules</caption>
        <thead>
          <tr>
            <th scope="col">Rule</th>
            <th scope="col">Sensor</th>
            <th scope="col">Warning |z|</th>
            <th scope="col">Alert |z|</th>
          </tr>
        </thead>
        <tbody>
          {draft.sensors.map((s) => {
            const rule = rules.get(s.tag);
            return (
              <tr key={s.tag}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`|z| rule on ${s.tag}`}
                    checked={!!rule}
                    onChange={(e) => setRule(s.tag, e.target.checked ? {} : null)}
                  />
                </td>
                <td>
                  {s.tag}
                  {s.required && <span className="sec">, required</span>}
                </td>
                <td>
                  {rule && (
                    <NumberCell
                      label={`${s.tag} warning |z|`}
                      value={rule.warning}
                      onChange={(warning) => setRule(s.tag, { warning })}
                    />
                  )}
                </td>
                <td>
                  {rule && (
                    <NumberCell
                      label={`${s.tag} alert |z|`}
                      value={rule.alert}
                      onChange={(alert) => setRule(s.tag, { alert })}
                    />
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}
