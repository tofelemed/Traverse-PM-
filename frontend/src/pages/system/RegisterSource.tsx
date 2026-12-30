import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type GatewaySource, changeSource, deleteSource, registerSource } from "../../api/registry";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Badge, Dialog, Panel, Problems } from "../../components/ui";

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

/** Every registered gateway source, with its tag count; a source no tag names can be
 * deleted. */
export function RegisteredSources({
  sources,
  editable,
}: {
  sources: GatewaySource[];
  editable: boolean;
}) {
  const client = useQueryClient();
  const [editing, setEditing] = useState<GatewaySource | null>(null);
  const [removing, setRemoving] = useState<GatewaySource | null>(null);
  return (
    <Panel title="Registered sources" actions={<Badge>{sources.length}</Badge>}>
      <div className="tw">
        <table className="tb">
          <thead>
            <tr>
              <th>Code</th>
              <th>Name</th>
              <th>Description</th>
              <th style={{ textAlign: "right" }}>Tags</th>
              {editable && <th aria-label="Actions" />}
            </tr>
          </thead>
          <tbody>
            {sources.map((x) => (
              <tr key={x.code}>
                <td className="mono">{x.code}</td>
                <td>{x.name}</td>
                <td className="sec" style={{ whiteSpace: "normal" }}>
                  {x.description}
                </td>
                <td className="num" style={{ textAlign: "right" }}>
                  {x.tags}
                </td>
                {editable && (
                  <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                    <button
                      className="btn btn-s btn-sm"
                      type="button"
                      onClick={() => setEditing(x)}
                    >
                      Edit
                    </button>{" "}
                    {x.tags === 0 && (
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() => setRemoving(x)}
                      >
                        Delete
                      </button>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {sources.length === 0 && <p className="sec s13">No gateway source is registered yet.</p>}
      {editing && <RegisterSourceDialog existing={editing} onClose={() => setEditing(null)} />}
      {removing && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setRemoving(null)}
          title={`Delete ${removing.code}?`}
          consequence="No tag names this source. It is removed from the register, and new tags can no longer name it."
          confirmLabel="Delete source"
          danger
          onConfirm={async () => {
            await deleteSource(removing.code);
            await client.invalidateQueries({ queryKey: ["gateway-sources"] });
            setRemoving(null);
          }}
        />
      )}
    </Panel>
  );
}
