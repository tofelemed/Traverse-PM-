import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type GatewaySource, changeSource, deleteSource, registerSource } from "../../api/registry";
import { RowMenu } from "../../components/RowMenu";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Dialog, Problems } from "../../components/ui";

/**
 * Register a gateway source (data governance G3). Tags can only name registered sources,
 * so a mistyped source never becomes a tag that receives nothing. A code that matches a
 * registered one apart from case, separators or leading zeros is refused as a near miss.
 * Given an `existing` source, it edits the name and description; the code never changes,
 * since it is what the gateway sends.
 */
export function RegisterSourceDialog({
  code: seen,
  existing,
  onClose,
}: {
  /** A source that has sent data but is not registered: its code is fixed. */
  code?: string;
  existing?: GatewaySource;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [code, setCode] = useState(existing?.code ?? seen ?? "");
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const save = useMutation({
    mutationFn: () =>
      existing
        ? changeSource(existing.code, { name: name.trim(), description: description.trim() })
        : registerSource({
            code: code.trim(),
            name: name.trim(),
            description: description.trim(),
          }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["gateway-sources"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={existing ? `Edit ${existing.code}` : "Register a gateway source"}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={!code.trim() || !name.trim() || save.isPending}
            onClick={() => save.mutate()}
          >
            {existing ? "Save" : "Register"}
          </button>
        </>
      }
    >
      <div className="fld">
        <label htmlFor="rs-c">Code, as the gateway sends it</label>
        <input
          id="rs-c"
          className="in mono"
          value={code}
          readOnly={!!seen || !!existing}
          placeholder="For example gw-site-a-01"
          onChange={(e) => setCode(e.target.value)}
        />
      </div>
      <div className="fld">
        <label htmlFor="rs-n">Name</label>
        <input
          id="rs-n"
          className="in"
          value={name}
          placeholder="For example Site A OT gateway"
          onChange={(e) => setName(e.target.value)}
        />
      </div>
      <div className="fld">
        <label htmlFor="rs-d">Description</label>
        <input
          id="rs-d"
          className="in"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </div>
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

/** Edit a registered gateway source; one that no tag names can be deleted. */
export function SourceActions({ source }: { source: GatewaySource }) {
  const client = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  return (
    <>
      <RowMenu
        of={source.code}
        actions={[
          { label: "Edit", onSelect: () => setEditing(true) },
          source.tags === 0 && {
            label: "Delete",
            danger: true,
            onSelect: () => setRemoving(true),
          },
        ]}
      />
      {editing && <RegisterSourceDialog existing={source} onClose={() => setEditing(false)} />}
      <ConfirmDialog
        open={removing}
        onOpenChange={setRemoving}
        title={`Delete ${source.code}?`}
        consequence="No tag names this source. It is removed from the register, and new tags can no longer name it."
        confirmLabel="Delete source"
        danger
        onConfirm={async () => {
          await deleteSource(source.code);
          await client.invalidateQueries({ queryKey: ["gateway-sources"] });
          setRemoving(false);
        }}
      />
    </>
  );
}
