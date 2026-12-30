import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type TagPatch, changeTag, fetchRoles, fetchUnits } from "../../api/registry";
import type { Tag } from "../../api/types";
import { Dialog, Problems } from "../../components/ui";

const text = (v: number | null) => (v === null ? "" : String(v));

/** A number field: blank is "none" where `optional`, otherwise a problem. */
function parse(raw: string, what: string, optional: boolean, problems: string[]): number | null {
  const v = raw.trim().replace(",", ".");
  if (!v) {
    if (!optional) problems.push(`Give the ${what}.`);
    return null;
  }
  const n = Number(v);
  if (!Number.isFinite(n)) problems.push(`The ${what} is not a number.`);
  return n;
}

/**
 * Change a tag's unit, instrument range, DCS alarm limits (PHI-001 §5.3) and description. A
 * unit change on a tag that models in service use needs confirming: those models are then
 * asked to retrain, and alarm limits not given anew are cleared. Once history is stored the
 * unit is fixed: a signal in another unit is a new tag.
 */
export function EditTagDialog({ tag, onClose }: { tag: Tag; onClose: () => void }) {
  const [unit, setUnit] = useState(tag.unit);
  const units = useQuery({
    queryKey: ["units"],
    queryFn: ({ signal }) => fetchUnits(signal),
    staleTime: Infinity,
  });
  const roles = useQuery({ queryKey: ["roles"], queryFn: ({ signal }) => fetchRoles(signal) });
  // A tag with a role uses a unit of the role's quantity; one without may use any.
  const quantity = roles.data?.find((r) => r.code === tag.role)?.quantity;
  const choices = (units.data ?? []).filter((q) => !quantity || q.code === quantity);
  const listed = choices.some((q) => q.units.some((u) => u.symbol === tag.unit));
  const [lo, setLo] = useState(text(tag.range_lo));
  const [hi, setHi] = useState(text(tag.range_hi));
  const [alarmLo, setAlarmLo] = useState(text(tag.alarm_lo));
  const [alarmHi, setAlarmHi] = useState(text(tag.alarm_hi));
  const [description, setDescription] = useState(tag.description);
  const [confirm, setConfirm] = useState(false);
  const [tried, setTried] = useState(false);
  const client = useQueryClient();

  const problems: string[] = [];
  const unitChanges = unit.trim() !== tag.unit;
  if (!unit.trim()) problems.push("Give the unit.");
  const patch: TagPatch = {
    unit: unit.trim(),
    range_lo: parse(lo, "range low", false, problems) ?? undefined,
    range_hi: parse(hi, "range high", false, problems) ?? undefined,
    alarm_lo: parse(alarmLo, "alarm low", true, problems),
    alarm_hi: parse(alarmHi, "alarm high", true, problems),
    description: description.trim(),
    confirm_unit_change: unitChanges && confirm,
  };

  const save = useMutation({
    mutationFn: () => changeTag(tag.id, patch),
    onSuccess: async () => {
      await Promise.all(
        [["tags"], ["models"], ["reviews"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      );
      onClose();
    },
  });

  const field = (
    id: string,
    label: string,
    value: string,
    set: (v: string) => void,
    hint?: string,
  ) => (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        className="in num"
        inputMode="decimal"
        value={value}
        placeholder={hint}
        onChange={(e) => set(e.target.value)}
      />
    </div>
  );

  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Edit tag ${tag.source_name}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => {
              setTried(true);
              if (!problems.length) save.mutate();
            }}
          >
            Save tag
          </button>
        </>
      }
    >
      <div className="fg">
        <div className="fld">
          <label htmlFor="et-u">Unit</label>
          <select
            id="et-u"
            className="sl"
            value={unit}
            disabled={tag.has_history}
            aria-describedby={tag.has_history ? "et-u-fixed" : undefined}
            onChange={(e) => setUnit(e.target.value)}
          >
            {!listed && (
              <option value={tag.unit}>{tag.unit || "None"} (not in the units list)</option>
            )}
            {choices.map((q) => (
              <optgroup key={q.code} label={q.name}>
                {q.units.map((u) => (
                  <option key={u.symbol} value={u.symbol}>
                    {u.symbol} ({u.name})
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
          {tag.has_history && (
            <span id="et-u-fixed" className="meta">
              History is stored in {tag.unit || "this unit"}, so the unit is fixed. For a signal in
              another unit, register a new tag and map it to the role.
            </span>
          )}
        </div>
        <div className="fld">
          <label htmlFor="et-d">Description</label>
          <input
            id="et-d"
            className="in"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        {field("et-lo", `Instrument range, low (${unit || "unit"})`, lo, setLo)}
        {field("et-hi", `Instrument range, high (${unit || "unit"})`, hi, setHi)}
        {field("et-alo", `Alarm low (${unit || "unit"})`, alarmLo, setAlarmLo, "None")}
        {field("et-ahi", `Alarm high (${unit || "unit"})`, alarmHi, setAlarmHi, "None")}
      </div>
      <p className="meta">
        The DCS alarm limits: forecasts on this sensor default to alarm high for a rising value and
        alarm low for a falling one. Leave blank where the DCS has none.
      </p>
      {unitChanges && (
        <label className="chk">
          <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
          <span>
            Change the unit from {tag.unit} to {unit.trim() || "none"}. Models in service that use
            this tag are asked to retrain; alarm limits not given anew are cleared.
          </span>
        </label>
      )}
      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
