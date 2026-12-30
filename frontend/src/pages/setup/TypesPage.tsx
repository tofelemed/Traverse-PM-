import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { setTypeRetired } from "../../api/registry";
import { type ModelTemplate, deleteTemplate } from "../../api/templates";
import { useMe } from "../../app/session";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Badge, HowTo, Loading, PageHeader, Panel } from "../../components/ui";
import { isModelEngineer } from "../admin/adminModel";
import { canEditRegistry } from "../registry/registryModel";
import { ExportPackButton, ImportPackDialog } from "./Packs";
import { TemplateEditor } from "./TemplateEditor";
import { roleKind, useEquipmentSetup } from "./setupModel";

/**
 * The equipment library (data governance G14): the types PMP ships with and the sensor roles
 * each can have. Nobody adds, edits or deletes them here; a site retires what it does not
 * use. Model templates and equipment packs are built on these types.
 */
export function TypesPage() {
  const me = useMe();
  const editable = canEditRegistry(me.data);
  const [params, setParams] = useSearchParams();
  const { rows, loading, types, templates, models } = useEquipmentSetup();
  const [editing, setEditing] = useState<ModelTemplate | "new" | null>(null);
  const [removing, setRemoving] = useState<ModelTemplate | null>(null);
  const [importing, setImporting] = useState(false);
  const [typeAction, setTypeAction] = useState<"retire" | "restore" | null>(null);
  const client = useQueryClient();
  const engineer = isModelEngineer(me.data);
  if (loading) return <Loading what="equipment types" />;

  const all = types.data ?? [];
  const type = all.find((t) => t.code === params.get("type")) ?? all[0];
  const equipmentOf = (code: string) => rows.filter((r) => r.node.asset_type === code);
  const pick = (code: string) => {
    params.set("type", code);
    setParams(params, { replace: true });
  };
  const mine = type ? equipmentOf(type.code) : [];
  const typeTemplates = (templates.data ?? []).filter((t) => t.asset_type === type?.code);
  const required = new Set(typeTemplates.flatMap((t) => t.required_roles));
  const mapped = (role: string) => mine.filter((r) => r.tags.some((t) => t.role === role)).length;
  const modelsFrom = (t: ModelTemplate) =>
    (models.data ?? []).filter(
      (m) => m.name === t.model_name && mine.some((r) => r.node.code === m.asset_code),
    ).length;

  return (
    <>
      <PageHeader
        crumbs={[{ label: "Setup overview", to: "/setup" }, { label: "Equipment types and roles" }]}
        title="Equipment types and roles"
        sub="The equipment library: each type and the sensor roles its equipment can have. Choose a type when adding equipment."
        actions={
          <>
            <HowTo title="Types and roles">
              A role is a sensor position on a type of equipment, such as drive-end bearing
              temperature on a centrifugal pump. Tags are mapped to roles, so one failure mode and
              one model template serve every pump of the same type. Types and roles come from the
              equipment library PMP ships with, classified to ISO 14224; they are the same at every
              site and change only with a PMP release. A site can retire a type or role it does not
              use.
            </HowTo>
            <Link className="btn btn-s" to="/setup/roles">
              Role catalogue
            </Link>
            {editable && (
              <button className="btn btn-s" type="button" onClick={() => setImporting(true)}>
                Import a pack
              </button>
            )}
          </>
        }
      />
      <div className="side3">
        <Panel title="Types" actions={<Badge>{all.length}</Badge>}>
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            {all.map((t) => {
              const on = t.code === type?.code;
              return (
                <button
                  key={t.code}
                  type="button"
                  aria-pressed={on}
                  onClick={() => pick(t.code)}
                  style={{
                    padding: "8px 12px",
                    border: 0,
                    borderLeft: `3px solid ${on ? "var(--traverse-action-primary)" : "transparent"}`,
                    borderRadius: 6,
                    background: on ? "var(--traverse-surface-selected)" : "transparent",
                    font: "inherit",
                    textAlign: "left",
                    cursor: "pointer",
                    color: "var(--traverse-text-primary)",
                  }}
                >
                  {t.name}
                  {t.iso_class && <Badge>{t.iso_class}</Badge>}
                  {t.retired && <Badge tone="neutral">Retired</Badge>}
                  <br />
                  <span className="meta">
                    {t.roles.length} roles · {equipmentOf(t.code).length} equipment
                  </span>
                </button>
              );
            })}
          </div>
        </Panel>
        {type && (
          <div className="col">
            <Panel
              title={`${type.name}: roles`}
              actions={
                <>
                  {editable && (
                    <button
                      className="btn btn-s btn-sm"
                      type="button"
                      onClick={() => setTypeAction(type.retired ? "restore" : "retire")}
                    >
                      {type.retired ? "Restore" : "Retire"}
                    </button>
                  )}
                  <ExportPackButton type={type.code} />
                </>
              }
            >
              <div className="tw">
                <table className="tb">
                  <thead>
                    <tr>
                      <th>Role</th>
                      <th>Description</th>
                      <th>Unit</th>
                      <th>Measures</th>
                      <th>Kind</th>
                      <th>Required</th>
                      <th style={{ textAlign: "right" }}>Mapped</th>
                    </tr>
                  </thead>
                  <tbody>
                    {type.roles.map((r) => (
                      <tr key={r.code}>
                        <td className="mono">{r.code}</td>
                        <td className="wn">{r.name}</td>
                        <td className="sec">{r.unit}</td>
                        <td className="sec wn">{r.quantity.replace(/_/g, " ")}</td>
                        <td>
                          <Badge>{roleKind(r.code)}</Badge>
                        </td>
                        <td>{required.has(r.code) ? "Yes" : "No"}</td>
                        <td className="num" style={{ textAlign: "right" }}>
                          {mapped(r.code)} of {mine.length}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {type.retired && (
                <p className="sec s13">
                  Retired: its equipment, roles, failure modes and templates are kept, but no new
                  equipment can be given this type.
                </p>
              )}
              {type.roles.length === 0 && (
                <p className="sec s13">The library gives this type no sensor roles.</p>
              )}
            </Panel>
            <Panel
              title={`Model templates for ${type.name}`}
              actions={
                <>
                  {engineer && (
                    <button
                      className="btn btn-s btn-sm"
                      type="button"
                      disabled={type.roles.length === 0}
                      onClick={() => setEditing("new")}
                    >
                      New template
                    </button>
                  )}
                  {typeTemplates.length > 0 && (
                    <Link className="btn btn-s btn-sm" to="/models?apply=template">
                      Apply a template
                    </Link>
                  )}
                </>
              }
            >
              {typeTemplates.length === 0 ? (
                <p className="sec s13">
                  No template for this type yet. A template builds the same model for every piece of
                  equipment of the type; start one here, or with Save as template on a model version
                  that works well.
                </p>
              ) : (
                <div className="tw">
                  <table className="tb">
                    <thead>
                      <tr>
                        <th>Template</th>
                        <th>Algorithm</th>
                        <th>Roles used</th>
                        <th>Operating mode</th>
                        <th style={{ textAlign: "right" }}>Models made</th>
                        {engineer && <th aria-label="Actions" />}
                      </tr>
                    </thead>
                    <tbody>
                      {typeTemplates.map((t) => {
                        const def = t.definition as { algorithm?: string; mode_filters?: string[] };
                        const used = t.required_roles.length + t.optional_roles.length;
                        return (
                          <tr key={t.id}>
                            <td style={{ whiteSpace: "normal" }}>
                              <b>{t.name}</b>
                              {t.description && <div className="meta">{t.description}</div>}
                            </td>
                            <td className="mono">{def.algorithm ?? "default"}</td>
                            <td>
                              {used === type.roles.length
                                ? `All ${used} roles`
                                : `${used} of ${type.roles.length} roles`}
                            </td>
                            <td className="mono sec" style={{ whiteSpace: "normal" }}>
                              {(def.mode_filters ?? []).join("; ") || "none"}
                            </td>
                            <td className="num" style={{ textAlign: "right" }}>
                              {modelsFrom(t)}
                            </td>
                            {engineer && (
                              <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                                <button
                                  className="btn btn-s btn-sm"
                                  type="button"
                                  onClick={() => setEditing(t)}
                                >
                                  Edit
                                </button>{" "}
                                <button
                                  className="btn btn-s btn-sm"
                                  type="button"
                                  onClick={() => setRemoving(t)}
                                >
                                  Remove
                                </button>
                              </td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
          </div>
        )}
      </div>
      {typeAction && type && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setTypeAction(null)}
          title={`${typeAction === "retire" ? "Retire" : "Restore"} ${type.name}?`}
          consequence={
            typeAction === "retire"
              ? "Its equipment, roles, failure modes and templates are kept. No new equipment can be given this type."
              : "New equipment can be given this type again."
          }
          confirmLabel={typeAction === "retire" ? "Retire type" : "Restore type"}
          danger={typeAction === "retire"}
          onConfirm={async () => {
            await setTypeRetired(type.id, typeAction === "retire");
            await client.invalidateQueries({ queryKey: ["asset-types"] });
            setTypeAction(null);
          }}
        />
      )}
      {editing && type && (
        <TemplateEditor
          type={type}
          template={editing === "new" ? undefined : editing}
          existing={typeTemplates.map((t) => t.name)}
          onClose={() => setEditing(null)}
        />
      )}
      {importing && <ImportPackDialog onClose={() => setImporting(false)} onImported={pick} />}
      {removing && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setRemoving(null)}
          title={`Remove template ${removing.name}?`}
          consequence="Models already made from it are kept. The template can no longer be applied."
          confirmLabel="Remove template"
          danger
          onConfirm={async () => {
            await deleteTemplate(removing.id);
            await client.invalidateQueries({ queryKey: ["templates"] });
            await client.invalidateQueries({ queryKey: ["model-templates"] });
            setRemoving(null);
          }}
        />
      )}
    </>
  );
}
