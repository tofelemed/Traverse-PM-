import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { savePlantTimeZone } from "../../api/admin";
import { errorMessages } from "../../api/client";
import { formatDateTime } from "../../app/format";
import { PLANT_ZONE_KEY, useMe, usePlantTimeZone } from "../../app/session";
import { setDisplayTimeZone, timeZoneLabel } from "../../app/timeRange";
import { HowTo, Loading, PageHeader, Panel, Problems } from "../../components/ui";
import { isAdministrator } from "../admin/adminModel";

const ZONES: readonly string[] = (() => {
  try {
    return Intl.supportedValuesOf("timeZone");
  } catch {
    return [];
  }
})();

function ZoneForm({ current, canEdit }: { current: string; canEdit: boolean }) {
  const client = useQueryClient();
  const [zone, setZone] = useState(current);
  const choices = ZONES.includes(current) ? ZONES : [current, ...ZONES];
  const save = useMutation({
    mutationFn: () => savePlantTimeZone(zone),
    onSuccess: (saved) => {
      setDisplayTimeZone(saved);
      // Every time on screen is drawn again in the new zone.
      client.setQueryData(PLANT_ZONE_KEY, saved);
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== PLANT_ZONE_KEY[0] });
    },
  });
  const now = new Date();
  return (
    <Panel title="Plant time zone">
      <div className="fld" style={{ maxWidth: 360 }}>
        <label htmlFor="pl-z">Time zone</label>
        <select
          id="pl-z"
          className="sl"
          value={zone}
          disabled={!canEdit}
          onChange={(e) => setZone(e.target.value)}
        >
          {choices.map((z) => (
            <option key={z} value={z}>
              {z.replace(/_/g, " ")}
            </option>
          ))}
        </select>
      </div>
      <p className="sec s13">
        Every time on screen is shown in this zone, and times you type are read in it; quiet hours
        and the daily digest follow it too. Times are stored in UTC, so changing the zone changes
        only how they are shown. Now: {formatDateTime(now, zone)} ({zone}); shown at present in{" "}
        {timeZoneLabel(now)}.
      </p>
      {canEdit ? (
        <button
          className="btn btn-p"
          type="button"
          style={{ alignSelf: "flex-start", marginTop: 12 }}
          disabled={zone === current || save.isPending}
          onClick={() => save.mutate()}
        >
          Save time zone
        </button>
      ) : (
        <p className="meta">Only an administrator can change it.</p>
      )}
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Panel>
  );
}

/** Settings that apply to the whole plant, chosen by the administrator. */
export function PlantPage() {
  const me = useMe();
  const zone = usePlantTimeZone();
  return (
    <>
      <PageHeader
        title="Plant settings"
        sub="Settings that apply to everyone at this plant"
        actions={
          <HowTo title="Plant settings">
            The administrator chooses the plant time zone. Each person sees the same times, whatever
            the time zone of their own computer.
          </HowTo>
        }
      />
      {zone.isPending ? (
        <Loading what="plant settings" />
      ) : zone.isError ? (
        <Problems messages={errorMessages(zone.error)} />
      ) : (
        <ZoneForm key={zone.data} current={zone.data} canEdit={isAdministrator(me.data)} />
      )}
    </>
  );
}
