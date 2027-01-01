import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { fetchAllAssets } from "../../api/assets";
import { fetchAssetTypes } from "../../api/registry";
import { type TemplateResult, applyTemplate, fetchTemplates } from "../../api/templates";
import { useAnnounce } from "../../app/liveContext";
import { Problems } from "../registry/common";

/**
 * Apply template (UC-07, FR-MOD-08): a model engineer picks an asset type's template and
 * its assets, previews how each role resolves to the asset's tag (gaps and skipped assets
 * listed, UC-07 2a), then creates a draft model per eligible asset, each submitted for
 * training at once. The results link to the new models.
 */
export function ApplyTemplate({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const types = useQuery({
    queryKey: ["asset-types"],
    queryFn: ({ signal }) => fetchAssetTypes(signal),
  });
  const assets = useQuery({
    queryKey: ["assets", "all"],
    queryFn: ({ signal }) => fetchAllAssets(signal),
  });
  const [type, setType] = useState("");
  const templates = useQuery({
    queryKey: ["model-templates", type],
    queryFn: ({ signal }) => fetchTemplates(type, signal),
    enabled: !!type,
  });
  const [templateId, setTemplateId] = useState<number | null>(null);
  const [unticked, setUnticked] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<TemplateResult[] | null>(null);
  const [results, setResults] = useState<TemplateResult[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [healthy, setHealthy] = useState(false);

  const ofType = (assets.data ?? []).filter((a) => a.asset_type === type);
  const chosen = ofType.filter((a) => !unticked.has(a.code)).map((a) => a.code);
  const template = templates.data?.find((t) => t.id === templateId) ?? templates.data?.[0];
  const roles = types.data?.find((t) => t.code === type)?.roles ?? [];
  const roleName = (code: string) =>
    roles.find((r) => r.code === code)?.name ?? code.replace(/_/g, " ");
  const ready = preview?.filter((r) => r.outcome === "ready").length ?? 0;

  function reset() {
    setPreview(null);
    setResults(null);
    setError(null);
  }

  async function run(isPreview: boolean) {
    if (!template) return;
    setBusy(true);
    setError(null);
    try {
      const done = await applyTemplate(template.id, chosen, isPreview, healthy);
      if (isPreview) setPreview(done);
      else {
        setResults(done);
        const made = done.filter((r) => r.outcome === "created").length;
        announce(`${made} model${made === 1 ? "" : "s"} created and queued for training`);
        void client.invalidateQueries({ queryKey: ["models"] });
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const shown = results ?? preview;
  return (
    <section className="pnl" aria-labelledby="apply-title">
      <div className="pnlh">
        <h2 id="apply-title" className="pt">
          Apply a template
        </h2>
        <button type="button" className="link-button" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="field-row">
        <label className="fld fld-inline">
          <span>Equipment type</span>
          <select
            className="in"
            value={type}
            onChange={(e) => {
              setType(e.target.value);
              setTemplateId(null);
              setUnticked(new Set());
              reset();
            }}
          >
            <option value="">Choose…</option>
            {(types.data ?? []).map((t) => (
              <option key={t.code} value={t.code}>
                {t.name}
              </option>
            ))}
          </select>
        </label>
        {type && (
          <label className="fld fld-inline">
            <span>Template</span>
            <select
              className="in"
              value={template?.id ?? ""}
              disabled={!templates.data?.length}
              onChange={(e) => {
                setTemplateId(Number(e.target.value));
                reset();
              }}
            >
              {(templates.data ?? []).map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} (models named {t.model_name})
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {type && templates.isSuccess && !templates.data.length && (
        <p className="sec">
          No template for this type yet. Make one in the{" "}
          <Link to={`/setup/types?type=${encodeURIComponent(type)}`}>equipment library</Link>.
        </p>
      )}
      {template && (
        <>
          <p className="sec s13">
            Required roles: {template.required_roles.map(roleName).join(", ") || "none"}. Optional
            roles: {template.optional_roles.length}.
          </p>
          <fieldset className="event-choices" disabled={busy || !!results}>
            <legend>
              Assets ({chosen.length} of {ofType.length})
            </legend>
            {ofType.map((a) => (
              <label key={a.code} className="fld fld-inline">
                <input
                  type="checkbox"
                  checked={!unticked.has(a.code)}
                  onChange={(e) => {
                    const next = new Set(unticked);
                    if (e.target.checked) next.delete(a.code);
                    else next.add(a.code);
                    setUnticked(next);
                    reset();
                  }}
                />
                {a.code}
              </label>
            ))}
          </fieldset>
          <label className="chk">
            <input
              type="checkbox"
              checked={healthy}
              onChange={(e) => setHealthy(e.target.checked)}
            />
            <span>Every equipment chosen was healthy in the training periods.</span>
          </label>
          <div className="form-actions">
            <button
              type="button"
              className="btn btn-s"
              disabled={busy || !chosen.length || !!results}
              onClick={() => void run(true)}
            >
              Preview
            </button>
            <button
              type="button"
              className="btn btn-p"
              disabled={busy || !preview || !ready || !!results || !healthy}
              onClick={() => void run(false)}
            >
              {busy && preview ? "Creating…" : `Create ${ready} model${ready === 1 ? "" : "s"}`}
            </button>
          </div>
        </>
      )}
      <Problems error={error} />
      {shown && (
        <div className="tw">
          <table className="tb">
            <caption className="sr">{results ? "Results per asset" : "Preview per asset"}</caption>
            <thead>
              <tr>
                <th scope="col">Equipment</th>
                <th scope="col">Outcome</th>
                <th scope="col">Sensors by role</th>
                <th scope="col">Gaps (left out)</th>
                <th scope="col">Model</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.asset}>
                  <td>{r.asset}</td>
                  <td className={r.outcome === "skipped" ? "overdue wn" : undefined}>
                    {r.outcome === "ready" ? "will be created" : r.outcome}
                    {r.reason ? `: ${r.reason}` : ""}
                  </td>
                  <td className="s13 wn">
                    {Object.entries(r.tags)
                      .map(([role, tag]) => `${roleName(role)}: ${tag}`)
                      .join(", ") || "—"}
                  </td>
                  <td className="s13 wn">{r.missing_optional.map(roleName).join(", ") || "—"}</td>
                  <td>
                    {r.model_id ? (
                      <Link to={`/models/${r.model_id}/versions/1`}>Training…</Link>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
