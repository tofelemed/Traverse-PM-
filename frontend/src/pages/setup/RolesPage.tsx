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
import { HowTo, Loading, PageHeader, Panel } from "../../components/ui";
import { canEditRegistry } from "../registry/registryModel";
import { useTypeName } from "./typeName";
import { Count, FilterSearch, FilterSelect, FilterBar } from "../../components/filters";
import { RowMenu } from "../../components/RowMenu";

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
  const typeName = useTypeName();
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [action, setAction] = useState<Action | null>(null);
  if (roles.isPending) return <Loading what="the role catalogue" />;
  const quantityName = (c: string) => units.data?.find((q) => q.code === c)?.name ?? c;
  const all = roles.data ?? [];
  const types = [...new Set(all.flatMap((r) => r.types))].sort();
  const needle = q.trim().toLowerCase();
  const shown = all.filter(
    (r) =>
      (!type || r.types.includes(type)) && `${r.code} ${r.name}`.toLowerCase().includes(needle),
  );

  return (
    <>
      <PageHeader
        title="Role catalogue"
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
      <Panel>
        <FilterBar end={<Count shown={shown.length} of={all.length} what="roles" />}>
          <FilterSearch placeholder="Code or name" value={q} onChange={setQ} />
          <FilterSelect
            label="Type"
            value={type}
            options={types.map((t) => ({ value: t, label: typeName(t) }))}
            onChange={setType}
          />
        </FilterBar>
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
              {shown.map((r) => (
                <tr key={r.code}>
                  <td className="mono">{r.code}</td>
                  <td title={r.description || undefined}>{r.name}</td>
                  <td className="sec">{quantityName(r.quantity)}</td>
                  <td className="sec">{r.unit}</td>
                  <td title={r.types.map(typeName).join(", ")}>
                    {r.types.length === 0
                      ? "No type"
                      : r.types.length === 1
                        ? typeName(r.types[0]!)
                        : `${r.types.length} types`}
                  </td>
                  <td>{r.retired ? "Retired" : "Current"}</td>
                  {editable && (
                    <td className="r">
                      <RowMenu
                        of={r.name}
                        actions={[
                          {
                            label: r.retired ? "Restore" : "Retire",
                            danger: !r.retired,
                            onSelect: () =>
                              setAction({ role: r, kind: r.retired ? "restore" : "retire" }),
                          },
                        ]}
                      />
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
