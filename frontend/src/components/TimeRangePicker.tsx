import * as Popover from "@radix-ui/react-popover";
import { type FormEvent, useState } from "react";

import { formatDate, formatDateTime, formatTime, fromZoneInput, toZoneInput } from "../app/format";
import { PRESETS, PRESET_LABELS, type Preset, timeZoneLabel, useTimeRange } from "../app/timeRange";
import { Icon } from "./icon";

/** "2026-10-21T14:05" for a datetime-local input, in the display time zone. */
function toLocalInput(date: Date): string {
  return toZoneInput(date);
}

const SHORT: Record<Preset, string> = {
  "1h": "1 h",
  "24h": "24 h",
  "7d": "7 d",
  "30d": "30 d",
  "90d": "90 d",
};

/** With its year when that is not this one. */
function moment(at: Date): string {
  const text = formatDateTime(at);
  return formatDate(at).endsWith(formatDate(new Date()).slice(-4))
    ? text
    : `${formatDate(at)} ${formatTime(at)}`;
}

/**
 * The page's time range (PDS §2.2, §5): presets 1 h to 90 d or a custom range, always
 * labelled with the time zone. It lives in the URL, so a link opens the same period, and
 * every trend on the page follows it.
 */
export function TimeRangePicker() {
  const { range, setPreset, setCustom } = useTimeRange();
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const zone = timeZoneLabel();
  const label = range.preset
    ? PRESET_LABELS[range.preset]
    : `${moment(range.from)} to ${moment(range.to)}`;

  const onOpenChange = (next: boolean) => {
    if (next) {
      setFrom(toLocalInput(range.from));
      setTo(toLocalInput(range.to));
      setProblem(null);
    }
    setOpen(next);
  };

  const apply = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const start = fromZoneInput(from);
    const end = fromZoneInput(to);
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
      setProblem("Enter both a start and an end.");
      return;
    }
    if (start >= end) {
      setProblem("The end must be after the start.");
      return;
    }
    if (end.getTime() > Date.now() + 60_000) {
      setProblem("The end cannot be in the future.");
      return;
    }
    setCustom(start, end);
    setOpen(false);
  };

  return (
    <Popover.Root open={open} onOpenChange={onOpenChange}>
      <Popover.Trigger className="trp-trigger">
        <span>{label}</span>
        <span className="sec">{zone}</span>
        <Icon d="M6 9l6 6 6-6" size={16} />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="trp"
          align="end"
          sideOffset={6}
          aria-label="Choose a time range"
        >
          <div className="seg" role="group" aria-label="Presets">
            {PRESETS.map((preset) => (
              <button
                key={preset}
                type="button"
                className={range.preset === preset ? "on" : undefined}
                aria-pressed={range.preset === preset}
                aria-label={PRESET_LABELS[preset]}
                onClick={() => {
                  setPreset(preset);
                  setOpen(false);
                }}
              >
                {SHORT[preset]}
              </button>
            ))}
          </div>
          <form className="trp-custom" onSubmit={apply} noValidate>
            <span className="meta">Custom range, {zone}</span>
            <div className="fg">
              <div className="fld">
                <label htmlFor="trp-from">From</label>
                <input
                  id="trp-from"
                  className="in"
                  type="datetime-local"
                  value={from}
                  onChange={(event) => setFrom(event.target.value)}
                />
              </div>
              <div className="fld">
                <label htmlFor="trp-to">To</label>
                <input
                  id="trp-to"
                  className="in"
                  type="datetime-local"
                  value={to}
                  onChange={(event) => setTo(event.target.value)}
                />
              </div>
            </div>
            {problem && (
              <span className="err" role="alert">
                {problem}
              </span>
            )}
            <button type="submit" className="btn btn-p btn-sm">
              Apply
            </button>
          </form>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
