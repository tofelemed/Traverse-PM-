import { type Deadline, actByReason, actByText, actByTone } from "../app/actBy";
import { Pill } from "./ui";

/** The latest day to start the work; marked when it has come or is before the due date. */
export function ActBy({
  of,
  due,
  sentence,
}: {
  of: Deadline;
  due?: string | null;
  /** "Act by 28 Dec" where no heading says what the date is. */
  sentence?: boolean;
}) {
  const text = actByText(of);
  if (!text) return null;
  const tone = actByTone(of, due);
  const shown = !sentence ? text : text === "Now" ? "Act now" : `Act by ${text}`;
  return tone ? (
    <Pill tone={tone} title={actByReason(of)}>
      {shown}
    </Pill>
  ) : (
    <span title={actByReason(of)}>{shown}</span>
  );
}
