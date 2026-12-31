import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { fetchLoopChoices, linkLoops } from "../../api/loops";
import { Badge, Dialog, Empty, Loading, Problems } from "../../components/ui";

/** Choose the control loops and instruments that belong to an equipment. */
export function LinkLoopsDialog({
  assetId,
  code,
  onClose,
}: {
  assetId: number;
  code: string;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [filter, setFilter] = useState("");
  // What the user changed; everything else stays as it is linked.
  const [changed, setChanged] = useState<Record<string, boolean>>({});
  const choices = useQuery({
    queryKey: ["assets", assetId, "loops", "choices"],
    queryFn: ({ signal }) => fetchLoopChoices(assetId, signal),
  });
  const loops = (choices.data?.loops ?? []).map((x) => ({
    ...x,
    key: `loop/${x.site}/${x.loop_id}`,
    name: x.loop_id,
  }));
  const instruments = (choices.data?.instruments ?? []).map((x) => ({
    ...x,
    key: `instrument/${x.site}/${x.device_id}`,
    name: x.tag_name ?? x.device_id,
  }));
  const isOn = (x: { key: string; linked: boolean }) => changed[x.key] ?? x.linked;
  const save = useMutation({
    mutationFn: () =>
      linkLoops(assetId, {
        loops: loops.filter(isOn).map(({ site, loop_id }) => ({ site, loop_id })),
        instruments: instruments.filter(isOn).map(({ site, device_id }) => ({ site, device_id })),
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["assets", assetId, "loops"] });
      onClose();
    },
  });
  const group = (
    title: string,
    items: { key: string; name: string; site: string; linked: boolean; suggested: boolean }[],
  ) => {
    const shown = items.filter(
      (x) => isOn(x) || x.name.toLowerCase().includes(filter.trim().toLowerCase()),
    );
    return (
      <fieldset className="fld">
        <legend>{title}</legend>
        <div style={{ maxHeight: 190, overflowY: "auto" }}>
          {shown.length === 0 && <Empty>None matches.</Empty>}
          {shown.map((x) => (
            <label key={x.key} className="fld fld-inline">
              <input
                type="checkbox"
                checked={isOn(x)}
                onChange={(e) => setChanged({ ...changed, [x.key]: e.target.checked })}
              />
              <span className="mono">{x.name}</span>
              <span className="sec s13">{x.site}</span>
              {x.suggested && <Badge tone="info">Likely</Badge>}
            </label>
          ))}
        </div>
      </fieldset>
    );
  };
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Control loops and instruments of ${code}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={!choices.data || save.isPending}
            onClick={() => save.mutate()}
          >
            Save
          </button>
        </>
      }
    >
      {choices.isError ? (
        <Problems messages={errorMessages(choices.error)} />
      ) : !choices.data ? (
        <Loading what="loops" />
      ) : loops.length + instruments.length === 0 ? (
        <Empty>
          No loop result or instrument message has arrived yet. An administrator connects the
          applications (PMP_KAFKA_SERVERS).
        </Empty>
      ) : (
        <>
          <p className="sec s13">
            &ldquo;Likely&rdquo; marks those with the number of this equipment or its tags.
          </p>
          <div className="fld">
            <label htmlFor="ll-f">Find</label>
            <input
              id="ll-f"
              className="in"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="For example 1002"
            />
          </div>
          {group("Control loops", loops)}
          {group("Instruments", instruments)}
        </>
      )}
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
