import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { fetchPlantCurrency, savePlantCurrency, savePlantTimeZone } from "../../api/admin";
import { errorMessages } from "../../api/client";
import { formatDateTime } from "../../app/format";
import { PLANT_ZONE_KEY, useMe, usePlantTimeZone } from "../../app/session";
import { setDisplayTimeZone } from "../../app/timeRange";
import { HowTo, PageHeader, Panel, Problems } from "../../components/ui";
import { unread } from "../../components/unread";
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
      <p className="meta" style={{ margin: "8px 0 0" }}>
        Now {formatDateTime(now, zone)}. Only the display changes; times are stored in UTC.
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

const CURRENCIES: readonly string[] = (() => {
  try {
    return Intl.supportedValuesOf("currency");
  } catch {
    return [];
  }
})();

function CurrencyForm({ current, canEdit }: { current: string | null; canEdit: boolean }) {
  const client = useQueryClient();
  const [currency, setCurrency] = useState(current ?? "");
  const save = useMutation({
    mutationFn: () => savePlantCurrency(currency),
    onSuccess: (saved) => {
      client.setQueryData(["plant", "currency"], saved);
      void client.invalidateQueries({ queryKey: ["reports"] });
    },
  });
  const names = new Intl.DisplayNames("en-GB", { type: "currency" });
  return (
    <Panel title="Currency">
      <div className="fld" style={{ maxWidth: 360 }}>
        <label htmlFor="pl-c">Currency of estimated values</label>
        <select
          id="pl-c"
          className="sl"
          value={currency}
          disabled={!canEdit}
          onChange={(e) => setCurrency(e.target.value)}
        >
          {!current && <option value="">Not chosen</option>}
          {CURRENCIES.map((c) => (
            <option key={c} value={c}>
              {c} {names.of(c)}
            </option>
          ))}
        </select>
      </div>
      <p className="meta" style={{ margin: "8px 0 0" }}>
        Values already entered are not converted.
      </p>
      {canEdit && (
        <button
          className="btn btn-p"
          type="button"
          style={{ alignSelf: "flex-start", marginTop: 12 }}
          disabled={!currency || currency === current || save.isPending}
          onClick={() => save.mutate()}
        >
          Save currency
        </button>
      )}
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Panel>
  );
}

/** Settings that apply to the whole plant, chosen by the administrator. */
export function PlantPage() {
  const me = useMe();
  const zone = usePlantTimeZone();
  const currency = useQuery({
    queryKey: ["plant", "currency"],
    queryFn: ({ signal }) => fetchPlantCurrency(signal),
  });
  const canEdit = isAdministrator(me.data);
  return (
    <>
      <PageHeader
        title="Plant settings"
        actions={
          <HowTo title="Plant settings">
            Everyone sees times in the plant time zone, whatever the time zone of their computer.
          </HowTo>
        }
      />
      {!zone.data ? (
        unread([zone], 2)
      ) : (
        <ZoneForm key={zone.data} current={zone.data} canEdit={canEdit} />
      )}
      {currency.data === undefined ? (
        unread([currency], 2)
      ) : (
        <CurrencyForm key={currency.data} current={currency.data} canEdit={canEdit} />
      )}
    </>
  );
}
