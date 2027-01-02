import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type AssetType, isAngle } from "../../api/registry";
import { type ModelTemplate, createTemplate, saveTemplate } from "../../api/templates";
import { useSeen } from "../../app/seen";
import { Dialog } from "../../components/ui";
import {
  type Period,
  type TemplateForm,
  type Use,
  definitionFrom,
  formFrom,
  formProblems,
} from "./templateForm";

/**
 * Create or change a model template for an equipment type: the roles its models use, the
 * training and validation periods (days before the template is applied), the operating
 * mode and the alert limits. A saved template's name is kept; a new one may not reuse one.
 */
export function TemplateEditor({
  type,
  template,
  draft,
  existing,
  onClose,
  onSaved,
}: {
  type: AssetType;
  template?: ModelTemplate;
  draft?: { model_name: string; definition: Record<string, unknown>; notes: string[] };
  existing: readonly string[];
  onClose: () => void;
  onSaved?: (saved: ModelTemplate) => void;
}) {
  const original = template?.definition ?? draft?.definition ?? null;
  const [form, setForm] = useState<TemplateForm>(() =>
    formFrom(type, original, {
      name: template?.name ?? "",
      model_name: template?.model_name ?? draft?.model_name ?? "main",
      description: template?.description ?? "",
    }),
  );
  const [tried, setTried] = useState(false);
  const roles = type.roles.map((r) => r.code);
  const client = useQueryClient();
  const taken = !template && existing.includes(form.name.trim());
  const problems = [
    ...formProblems(form, roles),
    ...(taken ? [`${type.name} already has a template named "${form.name.trim()}".`] : []),
  ];
  const { seen, onError } = useSeen(template?.updated_at);
  const save = useMutation({
    mutationFn: () => {
      const body = {
        asset_type: type.code,
        name: form.name.trim(),
        model_name: form.model_name.trim(),
        description: form.description.trim(),
        definition: definitionFrom(form, roles, original),
      };
      return template ? saveTemplate({ ...body, seen }) : createTemplate(body);
    },
    onError,
    onSuccess: async (saved) => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["templates"] }),
        client.invalidateQueries({ queryKey: ["model-templates"] }),
      ]);
      onSaved?.(saved);
      onClose();
    },
  });
  const set = <K extends keyof TemplateForm>(key: K, value: TemplateForm[K]) =>
    setForm((f) => ({ ...f, [key]: value }));
  const setPeriod = (i: number, part: keyof Period, value: string) =>
    set(
      "training",
      form.training.map((p, j) => (j === i ? { ...p, [part]: value } : p)),
    );

  return (
    <Dialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={template ? `Edit template ${template.name}` : `New model template for ${type.name}`}
      problems={[...(tried ? problems : []), ...(save.isError ? errorMessages(save.error) : [])]}
      onEdit={save.reset}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => {
              setTried(true);
              if (!problems.length) save.mutate();
            }}
          >
            Save template
          </button>
        </>
      }
    >
      {draft && draft.notes.length > 0 && (
        <div className="notice" role="note">
          <b>Not carried over from the model:</b>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {draft.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </div>
      )}
      <div className="fg">
        <div className="fld">
          <label htmlFor="te-name">Template name</label>
          <input
            id="te-name"
            className="in"
            value={form.name}
            disabled={!!template}
            onChange={(e) => set("name", e.target.value)}
            placeholder="For example standard"
          />
        </div>
        <div className="fld">
          <label htmlFor="te-model">Name of each model it creates</label>
          <input
            id="te-model"
            className="in mono"
            value={form.model_name}
            onChange={(e) => set("model_name", e.target.value)}
          />
        </div>
        <div className="fld span2">
          <label htmlFor="te-desc">Description</label>
          <input
            id="te-desc"
            className="in"
            value={form.description}
            onChange={(e) => set("description", e.target.value)}
            placeholder="For example: motor, process and bearing condition"
          />
        </div>
      </div>

      <fieldset className="te-set">
        <legend>Roles the models use</legend>
        <p className="sec s13">
          A model needs every required role mapped. Optional roles may be missing.
        </p>
        <div className="tw">
          <table className="tb">
            <thead>
              <tr>
                <th>Role</th>
                <th>Use</th>
                <th>Sensor alert rule (|z|)</th>
              </tr>
            </thead>
            <tbody>
              {type.roles
                .filter((r) => !isAngle(r))
                .map((r) => {
                  const rule = form.sensorRules[r.code]!;
                  const off = form.use[r.code] === "off";
                  const setRule = (patch: Partial<typeof rule>) =>
                    set("sensorRules", { ...form.sensorRules, [r.code]: { ...rule, ...patch } });
                  return (
                    <tr key={r.code}>
                      <td>
                        {r.name}
                        <div className="meta mono">{r.code}</div>
                      </td>
                      <td>
                        <select
                          className="sl"
                          aria-label={`Use of ${r.name}`}
                          value={form.use[r.code]}
                          onChange={(e) =>
                            set("use", { ...form.use, [r.code]: e.target.value as Use })
                          }
                        >
                          <option value="off">Not used</option>
                          <option value="optional">Optional</option>
                          <option value="required">Required</option>
                        </select>
                      </td>
                      <td>
                        <div className="te-rule">
                          <label className="chk">
                            <input
                              type="checkbox"
                              disabled={off}
                              checked={rule.on && !off}
                              onChange={(e) => setRule({ on: e.target.checked })}
                            />
                            <span>Alert on this sensor</span>
                          </label>
                          {rule.on && !off && (
                            <>
                              <span className="meta">warning</span>
                              <input
                                className="in num"
                                aria-label={`${r.name} warning limit`}
                                value={rule.warning}
                                onChange={(e) => setRule({ warning: e.target.value })}
                              />
                              <span className="meta">alert</span>
                              <input
                                className="in num"
                                aria-label={`${r.name} alert limit`}
                                value={rule.alert}
                                onChange={(e) => setRule({ alert: e.target.value })}
                              />
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
            </tbody>
          </table>
        </div>
      </fieldset>

      <fieldset className="te-set">
        <legend>Training and validation</legend>
        <p className="sec s13">In days before the template is applied.</p>
        {form.training.map((p, i) => (
          <div className="te-period" key={i}>
            <span>Training period {form.training.length > 1 ? i + 1 : ""}</span>
            <label>
              from
              <input
                className="in num"
                aria-label={`Training period ${i + 1} starts, days before`}
                value={p.start}
                onChange={(e) => setPeriod(i, "start", e.target.value)}
              />
            </label>
            <label>
              to
              <input
                className="in num"
                aria-label={`Training period ${i + 1} ends, days before`}
                value={p.end}
                onChange={(e) => setPeriod(i, "end", e.target.value)}
              />
              days before
            </label>
            {form.training.length > 1 && (
              <button
                className="btn btn-s btn-sm"
                type="button"
                onClick={() =>
                  set(
                    "training",
                    form.training.filter((_, j) => j !== i),
                  )
                }
              >
                Remove
              </button>
            )}
          </div>
        ))}
        <div>
          <button
            className="btn btn-s btn-sm"
            type="button"
            onClick={() => set("training", [...form.training, { start: "", end: "" }])}
          >
            Add a training period
          </button>
        </div>
        <div className="te-period">
          <span>Validation period</span>
          <label>
            from
            <input
              className="in num"
              aria-label="Validation period starts, days before"
              value={form.validation.start}
              onChange={(e) => set("validation", { ...form.validation, start: e.target.value })}
            />
          </label>
          <label>
            to
            <input
              className="in num"
              aria-label="Validation period ends, days before"
              value={form.validation.end}
              onChange={(e) => set("validation", { ...form.validation, end: e.target.value })}
            />
            days before
          </label>
        </div>
      </fieldset>

      <fieldset className="te-set">
        <legend>Operating mode and alert limits</legend>
        <div className="fld">
          <label htmlFor="te-filters">Operating-mode filters, one per line (optional)</label>
          <textarea
            id="te-filters"
            className="ta mono"
            rows={2}
            value={form.filters}
            onChange={(e) => set("filters", e.target.value)}
            placeholder="For example {motor_current} > 90"
          />
          <span className="meta">
            Write roles in braces. Roles: {roles.map((r) => `{${r}}`).join(", ")}
          </span>
        </div>
        <div className="te-period">
          <span>Deviation Index limits, %</span>
          <label>
            warning
            <input
              className="in num"
              aria-label="Deviation Index warning limit"
              value={form.di.warning}
              onChange={(e) => set("di", { ...form.di, warning: e.target.value })}
            />
          </label>
          <label>
            alert
            <input
              className="in num"
              aria-label="Deviation Index alert limit"
              value={form.di.alert}
              onChange={(e) => set("di", { ...form.di, alert: e.target.value })}
            />
          </label>
        </div>
      </fieldset>
    </Dialog>
  );
}
