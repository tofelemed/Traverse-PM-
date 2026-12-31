import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { type RuleSet, type RulesIn, fetchRules, previewRules, saveRules } from "../../api/admin";
import { ApiError } from "../../api/client";
import { fetchAllTags, fetchAssetTypes } from "../../api/registry";
import { formatDateTime } from "../../app/format";
import { useAnnounce } from "../../app/liveContext";
import { useMe } from "../../app/session";
import { Skeleton } from "../../components/Skeleton";
import { ReviewsPanel } from "../models/Reviews";
import { share } from "../models/builderModel";
import { Field, Problems } from "../registry/common";
import {
  RULE_LABELS,
  RULE_PARAMS,
  type RuleForm,
  isModelEngineer,
  overridesOf,
  ruleForm,
  ruleProblems,
} from "./adminModel";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { FilterBar, FilterSelect } from "../../components/filters";

const DAYS = [7, 30, 90];

/**
 * UC-04, FR-DQ-01, UCS §6.1: the data-quality rules everywhere, for a role of an asset type,
 * or for one tag (the most specific wins). A change is previewed on recent data first and
 * saved as a new, audited version that applies from the next cycle; if a tag would lose
 * more than 20 % of its data, saving needs a confirmation (UC-04 3a).
 */
export function RulesTab() {
  const me = useMe();
  const editable = isModelEngineer(me.data);
  const [kind, setKind] = useState<"global" | "role" | "tag">("global");
  const [typeRole, setTypeRole] = useState("");
  const [tagId, setTagId] = useState("");
  const types = useQuery({
    queryKey: ["asset-types"],
    queryFn: ({ signal }) => fetchAssetTypes(signal),
  });
  const tags = useQuery({
    queryKey: ["tags", "all"],
    queryFn: ({ signal }) => fetchAllTags(signal),
  });
  const scope =
    kind === "global"
      ? "global"
      : kind === "role"
        ? typeRole
          ? `role:${typeRole}`
          : null
        : tagId
          ? `tag:${tagId}`
          : null;
  const rules = useQuery({
    queryKey: ["dq-rules", scope],
    queryFn: ({ signal }) => fetchRules(scope!, signal),
    enabled: scope !== null,
  });

  return (
    <>
      <section className="pnl" aria-label="Scope">
        <FilterBar label="Scope of the rules">
          <FilterSelect
            label="Applies to"
            wide
            all={null}
            value={kind}
            options={[
              { value: "global", label: "Everywhere" },
              { value: "role", label: "A role of an equipment type" },
              { value: "tag", label: "One tag" },
            ]}
            onChange={(v) => setKind(v as typeof kind)}
          />
          {kind === "role" && (
            <FilterSelect
              label="Role"
              wide
              all="Choose…"
              value={typeRole}
              options={(types.data ?? []).flatMap((t) =>
                t.roles.map((r) => ({
                  value: `${t.code}/${r.code}`,
                  label: `${t.name}: ${r.name}`,
                })),
              )}
              onChange={setTypeRole}
            />
          )}
          {kind === "tag" && (
            <FilterSelect
              label="Tag"
              wide
              all="Choose…"
              value={tagId}
              options={(tags.data ?? []).map((t) => ({
                value: String(t.id),
                label: `${t.source_name} (${t.asset_code})`,
              }))}
              onChange={setTagId}
            />
          )}
          <span className="meta">The most specific rules win.</span>
        </FilterBar>
        {scope === null ? null : rules.isPending ? (
          <Skeleton rows={6} />
        ) : rules.isError ? (
          <p role="alert">The rules could not be loaded: {rules.error.message}</p>
        ) : (
          <RuleEditor
            key={`${scope}:${rules.data.version}`}
            rules={rules.data}
            editable={editable}
          />
        )}
      </section>
      <ReviewsPanel />
    </>
  );
}

function RuleEditor({ rules, editable }: { rules: RuleSet; editable: boolean }) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const [form, setForm] = useState<RuleForm>(() => ruleForm(rules.overrides));
  const [comment, setComment] = useState("");
  const [days, setDays] = useState(30);
  const [confirmed, setConfirmed] = useState(false);
  const body = (confirm: boolean): RulesIn => ({
    scope: rules.scope,
    overrides: overridesOf(form),
    comment: comment.trim(),
    confirm,
    days,
  });
  const preview = useMutation({ mutationFn: () => previewRules(body(false)) });
  const save = useMutation({
    mutationFn: () => saveRules(body(confirmed)),
    onSuccess: (saved) => {
      announce(`Rules saved as version ${saved.rules.version}`);
      void client.invalidateQueries({ queryKey: ["dq-rules"] });
      void client.invalidateQueries({ queryKey: ["model-reviews"] }); // a rule set closes them
    },
  });
  const problems = ruleProblems(form);
  const report = preview.data;
  const needsConfirm =
    !!report?.warning ||
    (save.error instanceof ApiError && save.error.problem.code === "preview_warning");
  const set = (name: string, value: string) => {
    setForm({ ...form, [name]: value });
    preview.reset();
    setConfirmed(false);
  };
  const dirty = editable && JSON.stringify(form) !== JSON.stringify(ruleForm(rules.overrides));

  return (
    <div role="group" aria-labelledby="rules-title">
      <UnsavedChanges dirty={dirty} />
      <h2 id="rules-title" className="pt">
        {rules.scope === "global" ? "Everywhere" : rules.scope}:{" "}
        {rules.version
          ? `version ${rules.version}${rules.created_at ? `, ${formatDateTime(new Date(rules.created_at))}` : ""}`
          : "no rules of its own"}
      </h2>
      {rules.comment && <p className="sec s13">{rules.comment}</p>}
      <table className="tb">
        <caption className="sr">Rule parameters</caption>
        <thead>
          <tr>
            <th scope="col">Rule</th>
            <th scope="col">This scope</th>
            <th scope="col">Default</th>
          </tr>
        </thead>
        <tbody>
          {RULE_PARAMS.map((p) => {
            const fallback = rules.defaults[p.name];
            return (
              <tr key={p.name}>
                <th scope="row">{p.label}</th>
                <td>
                  {p.kind === "switch" ? (
                    <select
                      className="in"
                      aria-label={p.label}
                      disabled={!editable}
                      value={form[p.name]}
                      onChange={(e) => set(p.name, e.target.value)}
                    >
                      <option value="">Inherit</option>
                      <option value="true">On</option>
                      <option value="false">Off</option>
                    </select>
                  ) : (
                    <span className="fld fld-inline">
                      <input
                        className="in builder-number"
                        type="number"
                        step="any"
                        aria-label={p.label}
                        placeholder="Inherit"
                        disabled={!editable}
                        value={form[p.name]}
                        onChange={(e) => set(p.name, e.target.value)}
                      />
                      <span className="sec s13">{p.unit}</span>
                    </span>
                  )}
                </td>
                <td className="sec">
                  {typeof fallback === "boolean"
                    ? fallback
                      ? "On"
                      : "Off"
                    : `${fallback} ${p.unit ?? ""}`}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {editable && (
        <>
          <div className="fg rules-why">
            <Field label="Why (kept with the version)">
              <input className="in" value={comment} onChange={(e) => setComment(e.target.value)} />
            </Field>
            <Field label="Preview over the last">
              <select
                className="in"
                value={days}
                onChange={(e) => {
                  setDays(Number(e.target.value));
                  preview.reset();
                }}
              >
                {DAYS.map((d) => (
                  <option key={d} value={d}>
                    {d} days
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <Problems
            problems={problems}
            error={preview.error ?? (needsConfirm ? null : save.error)}
          />
          <div className="builder-buttons">
            <button
              type="button"
              className="btn btn-s"
              disabled={!!problems.length || preview.isPending}
              onClick={() => preview.mutate()}
            >
              Preview
            </button>
            <button
              type="button"
              className="btn btn-p"
              disabled={
                !report || !!problems.length || (needsConfirm && !confirmed) || save.isPending
              }
              onClick={() => save.mutate()}
            >
              Save
            </button>
          </div>
          {report && (
            <div className="registry-report">
              <p role="status">
                With these rules, <strong>{share(report.excluded_share, 1)}</strong> of the scope's
                data over the last {days} days would be excluded.
              </p>
              {needsConfirm && (
                <div role="alert" className="key-once">
                  <p>Some tags would lose more than 20 % of their data.</p>
                  <label className="fld fld-inline">
                    <input
                      type="checkbox"
                      checked={confirmed}
                      onChange={(e) => setConfirmed(e.target.checked)}
                    />
                    <span>Save anyway</span>
                  </label>
                </div>
              )}
              <table className="tb">
                <caption>Tags most affected</caption>
                <thead>
                  <tr>
                    <th scope="col">Tag</th>
                    <th scope="col">Asset</th>
                    <th scope="col" className="num">
                      Excluded
                    </th>
                    <th scope="col">By rule</th>
                  </tr>
                </thead>
                <tbody>
                  {[...report.tags]
                    .sort((a, b) => b.excluded_share - a.excluded_share)
                    .slice(0, 20)
                    .map((t) => (
                      <tr key={t.tag_id} className={t.excluded_share > 0.2 ? "row-unack" : ""}>
                        <td>{t.source_name}</td>
                        <td>{t.asset_code}</td>
                        <td className="num">{share(t.excluded_share, 1)}</td>
                        <td>
                          {Object.entries(t.by_rule)
                            .filter(([, n]) => n > 0)
                            .map(([r, n]) => `${RULE_LABELS[r] ?? r} ${n.toLocaleString("en-GB")}`)
                            .join(", ") || "—"}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
