import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type Outage, extendOutage, planOutage } from "../../api/outages";
import { fromZoneInput, toZoneInput } from "../../app/format";
import { extensionProblem, outageProblems, useOutagesChanged } from "../../app/outages";
import { timeZoneLabel } from "../../app/timeRange";
import { Dialog, Problems } from "../../components/ui";

function TimeField({
  id,
  label,
  value,
  onChange,
  problem,
  help,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  problem?: string | null;
  help?: string;
}) {
  return (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        className="in"
        type="datetime-local"
        value={value}
        aria-invalid={!!problem}
        aria-describedby={problem || help ? `${id}-x` : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {(problem || help) && (
        <span id={`${id}-x`} className={problem ? "err" : "meta"}>
          {problem ?? help}
        </span>
      )}
    </div>
  );
}

export interface Place {
  id: number;
  code: string;
  name: string;
  level: string;
}

/** An equipment goes by its code, a unit or an area by its name. */
const nameOf = (place: Place) => (place.level === "equipment" ? place.code : place.name);

export function PlanOutageDialog({ place, onClose }: { place: Place; onClose: () => void }) {
  const [start, setStart] = useState(() => toZoneInput(new Date()));
  const [end, setEnd] = useState("");
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);
  const changed = useOutagesChanged();
  const spec = { start: fromZoneInput(start), end: fromZoneInput(end), reason: reason.trim() };
  const problems = tried ? outageProblems(spec) : {};
  const plan = useMutation({
    mutationFn: () =>
      planOutage(place.id, {
        start_at: spec.start.toISOString(),
        end_at: spec.end.toISOString(),
        reason: spec.reason,
      }),
    onSuccess: async () => {
      await changed("Outage planned");
      onClose();
    },
  });
  /** What the server refused is no longer what stands in the form. */
  const changing = (set: (value: string) => void) => (value: string) => {
    set(value);
    plan.reset();
  };
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Plan an outage of ${nameOf(place)}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={plan.isPending}
            onClick={() => {
              setTried(true);
              if (!Object.keys(outageProblems(spec)).length) plan.mutate();
            }}
          >
            Plan outage
          </button>
        </>
      }
    >
      <p className="sec s13">
        {place.level === "equipment"
          ? "No new alerts and no e-mails for it while it lasts."
          : "No new alerts and no e-mails for anything in it while it lasts."}
      </p>
      <div className="fg">
        <TimeField
          id="ot-s"
          label="Starts (required)"
          value={start}
          onChange={changing(setStart)}
          problem={problems.start}
          help={timeZoneLabel()}
        />
        <TimeField
          id="ot-e"
          label="Planned end (required)"
          value={end}
          onChange={changing(setEnd)}
          problem={problems.end}
        />
      </div>
      <div className="fld">
        <label htmlFor="ot-r">Reason (required)</label>
        <input
          id="ot-r"
          className="in"
          maxLength={200}
          value={reason}
          placeholder="For example turnaround"
          aria-invalid={!!problems.reason}
          aria-describedby={problems.reason ? "ot-r-x" : undefined}
          onChange={(e) => changing(setReason)(e.target.value)}
        />
        {problems.reason && (
          <span id="ot-r-x" className="err">
            {problems.reason}
          </span>
        )}
      </div>
      <Problems messages={plan.isError ? errorMessages(plan.error) : []} />
    </Dialog>
  );
}

export function ExtendOutageDialog({
  outage,
  of,
  onClose,
}: {
  outage: Outage;
  of: string;
  onClose: () => void;
}) {
  const [end, setEnd] = useState(() => toZoneInput(new Date(outage.end_at)));
  const [tried, setTried] = useState(false);
  const changed = useOutagesChanged();
  const until = fromZoneInput(end);
  const extend = useMutation({
    mutationFn: () => extendOutage(outage.id, until.toISOString()),
    onSuccess: async () => {
      await changed("Outage extended");
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Extend the outage of ${of}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={extend.isPending}
            onClick={() => {
              setTried(true);
              if (!extensionProblem(outage, until)) extend.mutate();
            }}
          >
            Extend
          </button>
        </>
      }
    >
      <TimeField
        id="oe-e"
        label="Planned end"
        value={end}
        onChange={(value) => {
          setEnd(value);
          extend.reset();
        }}
        problem={tried ? extensionProblem(outage, until) : null}
        help={timeZoneLabel()}
      />
      <Problems messages={extend.isError ? errorMessages(extend.error) : []} />
    </Dialog>
  );
}
