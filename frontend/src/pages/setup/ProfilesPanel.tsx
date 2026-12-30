import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type ImportProfile, deleteProfile, fetchProfiles } from "../../api/profiles";
import type { Tag } from "../../api/types";
import { useMe } from "../../app/session";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Badge, Panel, Problems } from "../../components/ui";
import { canEditRegistry } from "../registry/registryModel";
import { ProfileEditor } from "./ProfileEditor";
import { settingsSummary } from "./profileForm";

/** The import profiles: one per data source whose files differ from the plain format. */
export function ProfilesPanel({ tags }: { tags: readonly Tag[] }) {
  const me = useMe();
  const editable = canEditRegistry(me.data);
  const client = useQueryClient();
  const profiles = useQuery({
    queryKey: ["import-profiles"],
    queryFn: ({ signal }) => fetchProfiles(signal),
  });
  const [editing, setEditing] = useState<ImportProfile | "new" | null>(null);
  const [removing, setRemoving] = useState<ImportProfile | null>(null);
  const sources = [...new Set(tags.map((t) => t.source))].sort();
  const items = profiles.data ?? [];

  return (
    <Panel
      title="Import profiles"
      actions={
        <>
          <Badge>{items.length}</Badge>
          {editable && (
            <button className="btn btn-s btn-sm" type="button" onClick={() => setEditing("new")}>
              New profile
            </button>
          )}
        </>
      }
    >
      <p className="sec s13" style={{ marginTop: 0 }}>
        A profile says how one data source writes its files: columns, separator, time format and
        zone, its names for tags and the units it records them in. Pick it when uploading.
      </p>
      {profiles.isError ? (
        <Problems messages={errorMessages(profiles.error)} />
      ) : items.length === 0 ? (
        <p className="sec s13">
          No profiles yet. Files in the plain format (ISO 8601 times, registry tag names, registry
          units) need none.
        </p>
      ) : (
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th>Profile</th>
                <th>Data source</th>
                <th>How the files are written</th>
                <th style={{ textAlign: "right" }}>Aliases</th>
                <th style={{ textAlign: "right" }}>Unit rules</th>
                {editable && <th aria-label="Actions" />}
              </tr>
            </thead>
            <tbody>
              {items.map((p) => (
                <tr key={p.id}>
                  <td>
                    <b>{p.name}</b>
                    {p.description && <div className="meta">{p.description}</div>}
                  </td>
                  <td className="mono">{p.source}</td>
                  <td className="s13" style={{ whiteSpace: "normal" }}>
                    {settingsSummary(p.settings)}
                  </td>
                  <td className="num" style={{ textAlign: "right" }}>
                    {Object.keys(p.aliases).length}
                  </td>
                  <td className="num" style={{ textAlign: "right" }}>
                    {Object.keys(p.units).length}
                  </td>
                  {editable && (
                    <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() => setEditing(p)}
                      >
                        Edit
                      </button>{" "}
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() => setRemoving(p)}
                      >
                        Remove
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <ProfileEditor
          profile={editing === "new" ? null : editing}
          sources={sources}
          tags={tags}
          onClose={() => setEditing(null)}
        />
      )}
      {removing && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setRemoving(null)}
          title={`Remove import profile ${removing.name}?`}
          consequence="History already imported with it is kept. Uploads can no longer pick it."
          confirmLabel="Remove profile"
          danger
          onConfirm={async () => {
            await deleteProfile(removing.id);
            await client.invalidateQueries({ queryKey: ["import-profiles"] });
            setRemoving(null);
          }}
        />
      )}
    </Panel>
  );
}
