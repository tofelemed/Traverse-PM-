import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  type CatalogueRole,
  ROLE_CATALOGUE_CSV,
  fetchRoles,
  fetchUnits,
  setRoleRetired,
} from "../../api/registry";
import { useMe } from "../../app/session";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Badge, HowTo, Loading, PageHeader, Panel } from "../../components/ui";
import { canEditRegistry } from "../registry/registryModel";

type Action = { role: CatalogueRole; kind: "retire" | "restore" };

const VERB: Record<Action["kind"], string> = {
  retire: "Retire",
  restore: "Restore",
};

const CONSEQUENCE: Record<Action["kind"], string> = {
  retire: "Its tags, failure modes and templates are kept. No new tag can be mapped to it.",
  restore: "New tags can be mapped to it again.",
};

/** The roles of the equipment library (data governance G14): one code means one measurement
 * on every type. They come with PMP and change only with a release; a site can retire a
 * role it does not use. */
export function RolesPage() {
  const me = useMe();
  const editable = canEditRegistry(me.data);
  const client = useQueryClient();
  const roles = useQuery({
    queryKey: ["roles", "all"],
    queryFn: ({ signal }) => fetchRoles(signal, true),
  });
  const units = useQuery({
    queryKey: ["units"],
    queryFn: ({ signal }) => fetchUnits(signal),
    staleTime: Infinity,
  });
  const [action, setAction] = useState<Action | null>(null);
  if (roles.isPending) return <Loading what="the role catalogue" />;
  const quantityName = (c: string) => units.data?.find((q) => q.code === c)?.name ?? c;
  const all = roles.data ?? [];

  return (
    <>
      <PageHeader
        crumbs={[
          { label: "Setup overview", to: "/setup" },
          { label: "Equipment types and roles", to: "/setup/types" },
          { label: "Role catalogue" },
        ]}
        title="Role catalogue"
        sub="Every sensor role in the equipment library, defined once and shared by the types that have it"
        actions={
          <>
            <HowTo title="The role catalogue">
              A role code means one measurement in one quantity on every type. The roles come with
              PMP's equipment library and change only with a PMP release, so every site uses the
              same codes. A site can retire a role it does not use. The export lists them for
              preparing tag files: each tag's role must be one of these codes.
            </HowTo>
            <a className="btn btn-s" href={ROLE_CATALOGUE_CSV} download>
              Export CSV
            </a>
          </>
        }
      />
      <Panel title="Roles" actions={<Badge>{all.length}</Badge>}>
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th>Code</th>
                <th>Name</th>
                <th>Measures</th>
                <th>Default unit</th>
                <th>Used by</th>
                <th>Status</th>
                {editable && <th aria-label="Actions" />}
              </tr>
            </thead>
            <tbody>
              {all.map((r) => (
                <tr key={r.code}>
                  <td className="mono">{r.code}</td>
                  <td style={{ whiteSpace: "normal" }}>
                    {r.name}
                    {r.description && <div className="meta">{r.description}</div>}
                  </td>
                  <td className="sec">{quantityName(r.quantity)}</td>
                  <td className="sec">{r.unit}</td>
                  <td style={{ whiteSpace: "normal" }}>{r.types.join(", ") || "No type"}</td>
                  <td>
                    {r.retired ? <Badge>Retired</Badge> : <Badge tone="success">Current</Badge>}
                  </td>
                  {editable && (
                    <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() =>
                          setAction({ role: r, kind: r.retired ? "restore" : "retire" })
                        }
                      >
                        {r.retired ? "Restore" : "Retire"}
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {all.length === 0 && (
          <p className="sec s13">
            No roles: the equipment library has not been loaded. Run the database migration.
          </p>
        )}
      </Panel>
      {action && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setAction(null)}
          title={`${VERB[action.kind]} ${action.role.name}?`}
          consequence={CONSEQUENCE[action.kind]}
          confirmLabel={`${VERB[action.kind]} role`}
          danger={action.kind === "retire"}
          onConfirm={async () => {
            await setRoleRetired(action.role.code, action.kind === "retire");
            await client.invalidateQueries({ queryKey: ["roles"] });
            await client.invalidateQueries({ queryKey: ["asset-types"] });
            setAction(null);
          }}
        />
      )}
    </>
  );
}
