import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { changeTag, fetchRoles } from "../../api/registry";
import type { Tag } from "../../api/types";
import { numberField } from "../../app/numbers";
import { changesTo, heldIn, useSeen } from "../../app/seen";
import { Dialog, Problems } from "../../components/ui";
import { PairField } from "./PairField";
import { UnitSelect } from "./UnitSelect";
import { ZoneField } from "./ZoneField";
import { type ZoneTexts, readZones, useTakesZones } from "./zoneModel";

const text = (v: number | null) => (v === null ? "" : String(v));
const pair = (lo: number | null, hi: number | null): [string, string] => [text(lo), text(hi)];

/**
 * Change a tag's unit, instrument range, limits and description. A
 * unit change on a tag that models in service use needs confirming: those models are then
 * asked to retrain, and limits not given anew are cleared. Once history is stored the
 * unit is fixed: a signal in another unit is a new tag.
 */
export function EditTagDialog({ tag: shown, onClose }: { tag: Tag; onClose: () => void }) {
  const [tag] = useState(shown); // as it was when the change began, whatever is read meanwhile
  const { seen, onError } = useSeen<Partial<Tag>>(tag);
  const [unit, setUnit] = useState(tag.unit);
  const roles = useQuery({ queryKey: ["roles"], queryFn: ({ signal }) => fetchRoles(signal) });
  // A tag with a role uses a unit of the role's quantity; one without may use any.
  const quantity = roles.data?.find((r) => r.code === tag.role)?.quantity;
  const [range, setRange] = useState(pair(tag.range_lo, tag.range_hi));
  const [alarm, setAlarm] = useState(pair(tag.alarm_lo, tag.alarm_hi));
  const [trip, setTrip] = useState(pair(tag.trip_lo, tag.trip_hi));
  const [zones, setZones] = useState<ZoneTexts>([
    text(tag.zone_ab),
    text(tag.zone_bc),
    text(tag.zone_cd),
  ]);
  const takesZones = useTakesZones(tag.role, unit.trim()) || (tag.takes_zones && unit === tag.unit);
  const [description, setDescription] = useState(tag.description);
  const fixed = tag.has_history || tag.calculated;
  const [confirm, setConfirm] = useState(false);
  const [tried, setTried] = useState(false);
  const client = useQueryClient();

  const problems: string[] = [];
  const unitChanges = unit.trim() !== tag.unit;
  if (!unit.trim()) problems.push("Give the unit.");
  // Only what was changed is sent, so that what someone else saved meanwhile stays.
  const changes = changesTo<Partial<Tag>>(tag, {
    unit: unit.trim(),
    range_lo: numberField(range[0], "range low", problems) ?? undefined,
    range_hi: numberField(range[1], "range high", problems) ?? undefined,
    alarm_lo: numberField(alarm[0], "alarm low", problems, true),
    alarm_hi: numberField(alarm[1], "alarm high", problems, true),
    trip_lo: numberField(trip[0], "trip low", problems, true),
    trip_hi: numberField(trip[1], "trip high", problems, true),
    ...readZones(takesZones ? zones : ["", "", ""], problems),
    description: description.trim(),
  });

  const save = useMutation({
    mutationFn: () =>
      changeTag(tag.id, {
        ...changes,
        confirm_unit_change: unitChanges && confirm,
        seen: heldIn(seen, changes),
      }),
    onError,
    onSuccess: async () => {
      await Promise.all(
        [["tags"], ["models"], ["model-reviews"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      );
      onClose();
    },
  });

  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Edit tag ${tag.source_name}`}
      onEdit={save.reset}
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
          <UnitSelect
            id="et-u"
            value={unit}
            quantity={quantity}
            disabled={fixed}
            describedBy={fixed ? "et-u-fixed" : undefined}
            onChange={setUnit}
          />
          {fixed && (
            <span id="et-u-fixed" className="meta">
              {tag.calculated
                ? "The unit is that of the formula."
                : `History is stored in ${tag.unit || "this unit"}, so the unit is fixed. For another unit, register a new tag.`}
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
        <PairField
          id="et-lo"
          label={`Instrument range (${unit || "unit"})`}
          name="Range"
          value={range}
          onChange={setRange}
        />
        <PairField
          id="et-alo"
          label={`DCS alarm limits (${unit || "unit"})`}
          name="Alarm"
          value={alarm}
          onChange={setAlarm}
          placeholder="None"
        />
        <PairField
          id="et-tlo"
          label={`Trip limits (${unit || "unit"})`}
          name="Trip"
          value={trip}
          onChange={setTrip}
          placeholder="None"
        />
        {takesZones && <ZoneField id="et-z" unit={unit.trim()} value={zones} onChange={setZones} />}
      </div>
      <p className="meta">
        Forecasts give the time to the alarm limit{takesZones && ", or else to zone D"}, then to the
        trip limit.
      </p>
      {unitChanges && (
        <label className="chk">
          <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
          <span>
            Change the unit from {tag.unit} to {unit.trim() || "none"}. Models that use this tag
            need a retrain; limits not given again are cleared.
          </span>
        </label>
      )}
      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
