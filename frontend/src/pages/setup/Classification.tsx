import { CRITICALITIES } from "../../api/registry";
import type { Consequence } from "../../api/types";
import { CONSEQUENCES } from "../../app/criticality";
import { ReadError } from "../../components/Reads";
import { CLASS_LABEL, type useClassification } from "./useClassification";

const LEVELS: Consequence[] = ["High", "Medium", "Low"];
/** The fields of `useClassification`, for a form laid out with `.fg`. */
export function ClassificationFields({
  id,
  of,
  disabled,
  optional,
  touched,
}: {
  id: string;
  of: ReturnType<typeof useClassification>;
  disabled?: boolean;
  /** Offers to leave the class unset. */
  optional?: boolean;
  touched?: boolean;
}) {
  const { answers, setAnswers } = of;
  return (
    <>
      <fieldset className="conseq" disabled={disabled}>
        <legend>Consequence of failure (optional)</legend>
        {CONSEQUENCES.map(([key, label]) => (
          <div className="fld" key={key}>
            <label htmlFor={`${id}-${key}`}>{label}</label>
            <select
              id={`${id}-${key}`}
              className="sl"
              value={answers[key] ?? ""}
              onChange={(e) =>
                setAnswers({ ...answers, [key]: (e.target.value || null) as Consequence | null })
              }
            >
              <option value="">Not rated</option>
              {LEVELS.map((l) => (
                <option key={l}>{l}</option>
              ))}
            </select>
          </div>
        ))}
        <div className="fld">
          <label htmlFor={`${id}-spare`}>Spare installed</label>
          <select
            id={`${id}-spare`}
            className="sl"
            value={answers.spare_installed === null ? "" : answers.spare_installed ? "yes" : "no"}
            onChange={(e) =>
              setAnswers({
                ...answers,
                spare_installed: e.target.value ? e.target.value === "yes" : null,
              })
            }
          >
            <option value="">Not known</option>
            <option value="yes">Yes</option>
            <option value="no">No</option>
          </select>
        </div>
      </fieldset>
      <div className="fld">
        <label htmlFor={`${id}-class`}>Criticality</label>
        <select
          id={`${id}-class`}
          className="sl"
          value={of.criticality}
          disabled={disabled}
          onChange={(e) => of.choose(e.target.value)}
        >
          {optional && <option value="">Not set</option>}
          {CRITICALITIES.map((c) => (
            <option key={c} value={c}>
              {CLASS_LABEL[c]}
            </option>
          ))}
        </select>
      </div>
      {of.differs && (
        <div className="fld span2">
          <label htmlFor={`${id}-reason`}>
            Reason for {of.criticality} instead of {of.proposed}
          </label>
          <input
            id={`${id}-reason`}
            className="in"
            maxLength={200}
            value={of.reason}
            disabled={disabled}
            onChange={(e) => of.setReason(e.target.value)}
          />
          {touched && !of.reason.trim() && <span className="err">Enter the reason.</span>}
        </div>
      )}
      <ReadError reads={[of.proposal]} />
    </>
  );
}
