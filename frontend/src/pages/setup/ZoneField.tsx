import { HowTo } from "../../components/ui";
import { BOUNDARIES, type ZoneTexts } from "./zoneModel";

/** Where vibration zones A to D meet, each optional. */
export function ZoneField({
  id,
  unit,
  value,
  onChange,
}: {
  id: string;
  unit: string;
  value: ZoneTexts;
  onChange: (value: ZoneTexts) => void;
}) {
  return (
    <div className="fld span2">
      <span className="lb lbhelp">
        <label htmlFor={id}>Vibration zone limits ({unit})</label>
        <HowTo title="Vibration zone limits" label="Help on vibration zone limits">
          Take them from your licensed copy of the vibration standard or from the machine&apos;s
          manual. Zone C gives a warning and zone D an alert, whatever the model says.
        </HowTo>
      </span>
      <span className="pair">
        {BOUNDARIES.map((name, i) => (
          <label key={name} className="pair">
            <span className="sec">{name}</span>
            <input
              id={i === 0 ? id : undefined}
              className="in num"
              inputMode="decimal"
              aria-label={`Zone limit ${name}`}
              placeholder="None"
              value={value[i]}
              onChange={(e) =>
                onChange(
                  value.map((v, j) => (j === i ? e.target.value : v)) as unknown as ZoneTexts,
                )
              }
            />
          </label>
        ))}
      </span>
    </div>
  );
}
