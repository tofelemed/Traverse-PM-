/** The gateway sources an ingest key may send for (SEC-07). */
import * as Popover from "@radix-ui/react-popover";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { type ApiKey, setKeySources } from "../../api/admin";
import { errorMessages } from "../../api/client";
import { fetchSources } from "../../api/registry";
import { Dialog, Icon, Problems } from "../../components/ui";
import { unread } from "../../components/unread";
import { type KeySources, sourcesText } from "../admin/adminModel";

/** One select with several choices. */
export function SourcesField({
  value,
  onChange,
}: {
  value: KeySources;
  onChange: (value: KeySources) => void;
}) {
  const id = useId();
  const sources = useQuery({
    queryKey: ["gateway-sources"],
    queryFn: ({ signal }) => fetchSources(signal),
  });
  const registered = sources.data ?? [];
  // A source may have been deleted since the key was given it.
  const gone = (value ?? []).filter((code) => !registered.some((s) => s.code === code));
  const choices = [...registered, ...gone.map((code) => ({ code, name: "" }))];
  const choose = (code: string, on: boolean) =>
    onChange(on ? [...(value ?? []), code] : (value ?? []).filter((c) => c !== code));
  return (
    <div className="fld span2">
      <label id={`${id}-l`} htmlFor={id}>
        Gateway sources
      </label>
      <Popover.Root>
        <Popover.Trigger id={id} className="sl slm" aria-labelledby={`${id}-l ${id}`}>
          <span>{value?.length === 0 ? "Choose" : sourcesText(value)}</span>
          <Icon d="M6 9l6 6 6-6" size={16} />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content
            className="tt slm-list"
            align="start"
            sideOffset={4}
            aria-labelledby={`${id}-l`}
          >
            <label className="chk">
              <input
                type="checkbox"
                checked={value === null}
                onChange={(e) => onChange(e.target.checked ? null : [])}
              />
              All sources
            </label>
            {unread([sources], 2) ??
              choices.map((s) => (
                <label key={s.code} className="chk">
                  <input
                    type="checkbox"
                    checked={value?.includes(s.code) ?? false}
                    onChange={(e) => choose(s.code, e.target.checked)}
                  />
                  {s.code}
                  {s.name && s.name !== s.code && <span className="sec">{s.name}</span>}
                </label>
              ))}
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
    </div>
  );
}

export function ChangeSourcesDialog({ of, onClose }: { of: ApiKey; onClose: () => void }) {
  const client = useQueryClient();
  const [sources, setSources] = useState<KeySources>(of.sources);
  const save = useMutation({
    mutationFn: () => setKeySources(of.id, sources),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["api-keys"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Sources of ${of.name}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={sources?.length === 0 || save.isPending}
            onClick={() => save.mutate()}
          >
            Save
          </button>
        </>
      }
    >
      <p className="s13">Data of any other source is refused from the next message on.</p>
      <SourcesField value={sources} onChange={setSources} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
