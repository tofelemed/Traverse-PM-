/** What to write when a number is refused. */
export const NUMBER_HINT = "Write it as 42000 or 42000.5.";

/**
 * A number as people type it: a decimal point or comma, a minus sign, and spaces or repeated
 * marks between thousands ("1 250,5", "1,250.5", "−3.2"). Null when it is not a number, or
 * when it could be two different ones: "42,000" is 42 in one country and 42 000 in another,
 * and a wrong guess would be stored without a trace.
 */
export function readNumber(text: string): number | null {
  let t = text.trim().replace(/^[−–]/, "-");
  // Groups of three with a space or an apostrophe between them.
  if (/^-?\d{1,3}([\s']\d{3})+([.,]\d+)?$/.test(t)) t = t.replace(/[\s']/g, "");
  if (/^-?\d{1,3}(,\d{3}){2,}$/.test(t) || /^-?\d{1,3}(,\d{3})+\.\d+$/.test(t))
    t = t.replace(/,/g, "");
  else if (/^-?\d{1,3}(\.\d{3}){2,}$/.test(t) || /^-?\d{1,3}(\.\d{3})+,\d+$/.test(t))
    t = t.replace(/\./g, "");
  else if (/^-?[1-9]\d{0,2},\d{3}$/.test(t)) return null;
  t = t.replace(",", ".");
  return /^-?(\d+(\.\d*)?|\.\d+)$/.test(t) ? Number(t) : null;
}

/** `readNumber` for a comparison: NaN when the text is not a number. */
export const toNumber = (text: string): number => readNumber(text) ?? NaN;

/** A number field of a form: adds to `problems` what is wrong. Blank is allowed if `optional`. */
export function numberField(
  text: string,
  what: string,
  problems: string[],
  optional = false,
): number | null {
  if (!text.trim()) {
    if (!optional) problems.push(`Give the ${what}.`);
    return null;
  }
  const n = readNumber(text);
  if (n === null) problems.push(`The ${what} is not clear as a number. ${NUMBER_HINT}`);
  return n;
}
