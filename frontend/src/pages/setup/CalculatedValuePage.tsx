import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";

import {
  type CalculatedChoices,
  type CalculatedPreview,
  type CalculatedSetup,
  type CalculatedValue,
  type Formula,
  type FormulaConstant,
  addCalculated,
  changeCalculated,
  fetchCalculated,
  fetchCalculatedChoices,
  previewCalculated,
} from "../../api/calculated";
import { errorMessages } from "../../api/client";
import type { AssetNode } from "../../api/types";
import { nameBeside } from "../../app/format";
import { numberField } from "../../app/numbers";
import { find, nodesOfLevel, useScope } from "../../app/scope";
import { useSeen } from "../../app/seen";
import { Chart } from "../../components/Chart";
import { Empty, HowTo, KeyValues, PageHeader, Panel, Problems } from "../../components/ui";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { unread } from "../../components/unread";
import { PairField } from "./PairField";
import {
  type Points,
  RUNNING_ABOVE,
  type Typed,
  asked,
  blank,
  fits,
  lower,
  read,
  saved,
  wrongUnit,
} from "./calculatedModel";

const MAX_POINTS = 30;

/**
 * Add a value PMP calculates from other tags, or change one: the equipment and formula, the
 * tag for each input, the constants, and the last seven days before it is saved.
 */
export function CalculatedValuePage() {
  const [params, setParams] = useSearchParams();
  const { tree, read: plant } = useScope();
  const equipment = nodesOfLevel(tree, "equipment");
  const asset = find(equipment, Number(params.get("asset"))) ?? equipment[0];
  const tagId = Number(params.get("tag")) || null;
  const choices = useQuery({
    queryKey: ["calculated-values", "choices", asset?.code],
    queryFn: ({ signal }) => fetchCalculatedChoices(asset!.code, signal),
    enabled: !!asset,
  });
  const values = useQuery({
    queryKey: ["calculated-values", asset?.code],
    queryFn: ({ signal }) => fetchCalculated(asset!.code, signal),
    enabled: !!asset && !!tagId,
  });
  const value = values.data?.find((v) => v.tag.id === tagId);
  const pick = (id: string) => setParams({ asset: id }, { replace: true });
  const wait = unread(!asset ? [plant] : tagId ? [choices, values] : [choices]);
  return (
    <>
      <PageHeader
        parent={{
          label: "Tags and mapping",
          to: `/setup/tags${asset ? `?asset=${asset.id}` : ""}`,
        }}
        title={tagId ? `Change ${value?.tag.source_name ?? "a calculated value"}` : TITLE}
        actions={
          <HowTo title="Calculated values">
            The result is stored as a tag of the equipment, so trends, models and alerts use it like
            any other. Where an input is missing or the machine does not run, there is no value.
          </HowTo>
        }
      />
      {wait ??
        (!asset ? (
          <Panel>
            <Empty>No equipment yet.</Empty>
          </Panel>
        ) : tagId && !value ? (
          <Panel>
            <Empty>{asset.code} has no such calculated value.</Empty>
          </Panel>
        ) : (
          <Form
            key={`${asset.id}-${tagId}`}
            asset={asset}
            equipment={equipment}
            choices={choices.data!}
            value={value}
            onAsset={pick}
          />
        ))}
    </>
  );
}

const TITLE = "Add a calculated value";

interface Names {
  name: string;
  description: string;
}

function Form({
  asset,
  equipment,
  choices,
  value,
  onAsset,
}: {
  asset: AssetNode;
  equipment: AssetNode[];
  choices: CalculatedChoices;
  /** Given when it is changed: its equipment and formula stay. */
  value?: CalculatedValue;
  onAsset: (id: string) => void;
}) {
  const { formulas, tags } = choices;
  const [code, setCode] = useState(value?.formula ?? "");
  const formula = formulas.find((f) => f.code === code);
  const [typed, setTyped] = useState<Typed>(
    value && formula ? saved(formula, value) : { inputs: {}, texts: {}, curves: {} },
  );
  const [names, setNames] = useState<Names>({ name: "", description: "" });
  const [tried, setTried] = useState(false);
  const [done, setDone] = useState(false);
  const entered = JSON.stringify([code, typed, names]);
  const [untouched] = useState(entered);
  // The values may be read again while this form is open: it changes the one it began with.
  const begun = useSeen(value?.revision);
  const own = formulas.filter((f) => f.types.includes(asset.asset_type ?? ""));
  const others = formulas.filter((f) => !own.includes(f));
  const choose = (next: string) => {
    const f = formulas.find((x) => x.code === next);
    setCode(next);
    setTried(false);
    if (!f) return;
    setTyped(blank(f, tags, asset.code));
    setNames({ name: `${asset.code}.${f.code.toUpperCase()}`, description: f.name });
  };
  const option = (f: Formula) => (
    <option key={f.code} value={f.code}>
      {f.name}
    </option>
  );

  const problems: string[] = [];
  const setup: CalculatedSetup | null = formula
    ? { asset: asset.code, formula: formula.code, ...read(formula, typed, tags, problems) }
    : null;
  const key = JSON.stringify(setup);
  const look = useMutation({
    mutationFn: async (at: { key: string; setup: CalculatedSetup }) => ({
      key: at.key,
      data: await previewCalculated(at.setup),
    }),
  });
  // What was looked at is of no use once an input or a constant has changed.
  const seen = look.data?.key === key ? look.data.data : null;
  if (done) return <Navigate to={`/setup/tags?asset=${asset.id}`} />;
  return (
    <>
      <UnsavedChanges dirty={entered !== untouched} />
      <Panel>
        <div className="fg">
          <div className="fld">
            <label htmlFor="cv-a">Equipment</label>
            <select
              id="cv-a"
              className="sl"
              value={asset.id}
              disabled={!!value}
              onChange={(e) => onAsset(e.target.value)}
            >
              {equipment.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.code} {nameBeside(n.code, n.name)}
                </option>
              ))}
            </select>
          </div>
          <div className="fld">
            <label htmlFor="cv-f">Calculate</label>
            <select
              id="cv-f"
              className="sl"
              value={code}
              disabled={!!value}
              aria-describedby={formula ? "cv-f-help" : undefined}
              onChange={(e) => choose(e.target.value)}
            >
              {!formula && <option value="">Choose what to calculate</option>}
              {own.length > 0 && (
                <optgroup label={`For a ${(asset.asset_type_name ?? "").toLowerCase()}`}>
                  {own.map(option)}
                </optgroup>
              )}
              {[...new Set(others.map((f) => f.group))].map((group) => (
                <optgroup key={group} label={group}>
                  {others.filter((f) => f.group === group).map(option)}
                </optgroup>
              ))}
            </select>
            {formula && (
              <span id="cv-f-help" className="meta">
                {formula.help}
              </span>
            )}
          </div>
        </div>
      </Panel>
      {formula && (
        <>
          <Panel title="Inputs">
            <Inputs
              formula={formula}
              makes={(roles) => formulas.find((f) => f.role !== null && roles.includes(f.role))}
              onMake={value ? undefined : choose}
              tags={tags}
              asset={asset.code}
              chosen={typed.inputs}
              hidden={Object.entries(value?.inputs ?? {})
                .filter(([, i]) => i.tag_id === null)
                .map(([k]) => k)}
              onChange={(inputs) => setTyped({ ...typed, inputs })}
            />
          </Panel>
          <Panel title="Constants">
            <Constants formula={formula} tags={tags} typed={typed} onChange={setTyped} />
          </Panel>
          <Panel
            title="Last 7 days"
            actions={
              !seen && (
                <button
                  className="btn btn-p"
                  type="button"
                  disabled={look.isPending}
                  onClick={() => {
                    setTried(true);
                    if (setup && !problems.length) look.mutate({ key, setup });
                  }}
                >
                  {look.isPending ? "Calculating…" : "Calculate the last 7 days"}
                </button>
              )
            }
          >
            <Problems messages={tried ? problems : []} />
            <Problems
              messages={look.isError && look.variables.key === key ? errorMessages(look.error) : []}
            />
            {seen && setup && (
              <Save
                formula={formula}
                setup={setup}
                seen={seen}
                value={value}
                begun={begun}
                names={names}
                onNames={setNames}
                onSaved={() => setDone(true)}
              />
            )}
          </Panel>
        </>
      )}
    </>
  );
}

function Inputs({
  formula,
  tags,
  asset,
  chosen,
  hidden,
  makes,
  onMake,
  onChange,
}: {
  formula: Formula;
  tags: CalculatedChoices["tags"];
  asset: string;
  /** The formula whose result has one of these roles. */
  makes: (roles: string[]) => Formula | undefined;
  onMake?: (code: string) => void;
  chosen: Record<string, number>;
  /** Inputs whose tag is on equipment the user may not see. */
  hidden: string[];
  onChange: (chosen: Record<string, number>) => void;
}) {
  return (
    <div className="tw">
      <table className="tb">
        <thead>
          <tr>
            <th>Input</th>
            <th>Tag</th>
            <th>Unit</th>
          </tr>
        </thead>
        <tbody>
          {formula.inputs.map((i) => {
            const usable = tags.filter((t) => fits(i, t));
            const tag = tags.find((t) => t.id === chosen[i.key]);
            const other = tag ? undefined : wrongUnit(i, tags, asset);
            const known = tags.some(
              (t) => t.asset_code === asset && i.roles.includes(t.role ?? ""),
            );
            const first = tag || known ? undefined : makes(i.roles);
            return (
              <tr key={i.key}>
                <td>
                  {i.name}
                  {!i.required && <span className="sec"> (optional)</span>}
                </td>
                <td style={{ width: "55%" }}>
                  <select
                    className="sl"
                    aria-label={`Tag for ${lower(i.name)}`}
                    value={tag?.id ?? ""}
                    onChange={(e) => onChange({ ...chosen, [i.key]: Number(e.target.value) })}
                  >
                    <option value="">{i.required ? "Choose a tag" : "None"}</option>
                    {[...new Set(usable.map((t) => t.asset_code))].map((place) => (
                      <optgroup key={place} label={place}>
                        {usable
                          .filter((t) => t.asset_code === place)
                          .map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.source_name}
                              {t.description && ` ${t.description}`}
                            </option>
                          ))}
                      </optgroup>
                    ))}
                  </select>
                  {!tag && hidden.includes(i.key) && (
                    <div className="meta">It is on equipment you may not see.</div>
                  )}
                  {first && onMake && (
                    <div>
                      <button
                        className="btn btn-g btn-sm"
                        type="button"
                        onClick={() => onMake(first.code)}
                      >
                        Calculate {lower(first.name)} first
                      </button>
                    </div>
                  )}
                  {other && (
                    <div className="meta">
                      {other.source_name} is in {other.unit}, which cannot be used here.
                    </div>
                  )}
                </td>
                <td>
                  {tag ? tag.unit : <span className="sec">{i.units.slice(0, 4).join(", ")}</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Constants({
  formula,
  tags,
  typed,
  onChange,
}: {
  formula: Formula;
  tags: CalculatedChoices["tags"];
  typed: Typed;
  onChange: (typed: Typed) => void;
}) {
  const text = (key: string, v: string) =>
    onChange({ ...typed, texts: { ...typed.texts, [key]: v } });
  const shown = formula.constants.filter((c) => asked(c, typed.inputs, tags));
  const gate = formula.inputs.find((i) => i.key === formula.runs_on)!;
  const gateUnit = tags.find((t) => t.id === typed.inputs[gate.key])?.unit;
  const curves = shown.filter((c) => c.kind === "curve");
  return (
    <div className="col">
      <div className="fg f3">
        <Field
          id={`cv-${RUNNING_ABOVE}`}
          label={`Calculate while ${lower(gate.name)} is above${gateUnit ? ` (${gateUnit})` : ""}`}
        >
          <input
            id={`cv-${RUNNING_ABOVE}`}
            className="in num"
            inputMode="decimal"
            value={typed.texts[RUNNING_ABOVE] ?? ""}
            onChange={(e) => text(RUNNING_ABOVE, e.target.value)}
          />
        </Field>
        {shown
          .filter((c) => c.kind !== "curve")
          .map((c) => (
            <Field key={c.key} id={`cv-${c.key}`} label={labelOf(c)} help={c.help}>
              {c.kind === "choice" ? (
                <select
                  id={`cv-${c.key}`}
                  className="sl"
                  value={typed.texts[c.key]}
                  onChange={(e) => text(c.key, e.target.value)}
                >
                  {Object.entries(c.options).map(([k, name]) => (
                    <option key={k} value={k}>
                      {name}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  id={`cv-${c.key}`}
                  className="in num"
                  inputMode="decimal"
                  aria-describedby={c.help ? `cv-${c.key}-help` : undefined}
                  placeholder={`${c.low} to ${c.high}`}
                  value={typed.texts[c.key] ?? ""}
                  onChange={(e) => text(c.key, e.target.value)}
                />
              )}
            </Field>
          ))}
      </div>
      {curves.map((c) => (
        <CurvePoints
          key={c.key}
          curve={c}
          points={typed.curves[c.key] ?? []}
          onChange={(points) =>
            onChange({ ...typed, curves: { ...typed.curves, [c.key]: points } })
          }
        />
      ))}
    </div>
  );
}

const labelOf = (c: FormulaConstant) =>
  `${c.name}${c.unit ? ` (${c.unit})` : ""}${c.required ? "" : ", optional"}`;

function Field({
  id,
  label,
  help,
  children,
}: {
  id: string;
  label: string;
  help?: string;
  children: ReactNode;
}) {
  return (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      {children}
      {help && (
        <span id={`${id}-help`} className="meta">
          {help}
        </span>
      )}
    </div>
  );
}

/** A curve from a data sheet, point by point; between two points it is a straight line. */
function CurvePoints({
  curve,
  points,
  onChange,
}: {
  curve: FormulaConstant;
  points: Points;
  onChange: (points: Points) => void;
}) {
  const change = (row: number, place: 0 | 1, v: string) =>
    onChange(points.map((p, i) => (i !== row ? p : place === 0 ? [v, p[1]] : [p[0], v])));
  return (
    <div>
      <div className="cap">{curve.name}</div>
      <div className="tw" style={{ maxWidth: 420 }}>
        <table className="tb">
          <thead>
            <tr>
              <th>Point</th>
              <th className="num">{curve.x}</th>
              <th className="num">{curve.y}</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p, i) => (
              <tr key={i}>
                <td>{i + 1}</td>
                {([0, 1] as const).map((place) => (
                  <td key={place} className="num">
                    <input
                      className="in num"
                      inputMode="decimal"
                      aria-label={`${place ? curve.y : curve.x}, point ${i + 1}`}
                      value={p[place]}
                      onChange={(e) => change(i, place, e.target.value)}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {points.length < MAX_POINTS && (
        <button className="btn btn-g" type="button" onClick={() => onChange([...points, ["", ""]])}>
          Add a point
        </button>
      )}
    </div>
  );
}

/** "9 612 (95 %)" */
function share(n: number, of: number): string {
  return of ? `${n.toLocaleString()} (${Math.round((100 * n) / of)} %)` : "0";
}

/** What was calculated of the last seven days, and the name and range it is saved with. */
function Save({
  formula,
  setup,
  seen,
  value,
  begun,
  names: { name, description },
  onNames,
  onSaved,
}: {
  formula: Formula;
  setup: CalculatedSetup;
  seen: CalculatedPreview;
  value?: CalculatedValue;
  /** The revision the change began from. */
  begun: ReturnType<typeof useSeen<number | undefined>>;
  names: Names;
  onNames: (names: Names) => void;
  onSaved: () => void;
}) {
  const client = useQueryClient();
  const [range, setRange] = useState<[string, string]>([
    String(seen.range_lo),
    String(seen.range_hi),
  ]);
  const [tried, setTried] = useState(false);
  const problems: string[] = [];
  if (!value && !name.trim()) problems.push("Give the name.");
  const low = value ? 0 : numberField(range[0], "range low", problems);
  const high = value ? 0 : numberField(range[1], "range high", problems);
  const save = useMutation({
    mutationFn: () =>
      value
        ? changeCalculated(value.tag.id, {
            inputs: setup.inputs,
            constants: setup.constants,
            seen: begun.seen,
          })
        : addCalculated({
            ...setup,
            name: name.trim(),
            description: description.trim(),
            range_lo: low!,
            range_hi: high!,
          }),
    onSuccess: async () => {
      await Promise.all(
        [["tags"], ["calculated-values"], ["models"], ["model-reviews"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      );
      onSaved();
    },
    onError: begun.onError,
  });
  const times = seen.values + seen.stopped + seen.without_input + seen.impossible;
  return (
    <div className="col">
      <Chart
        from={Date.parse(seen.start)}
        to={Date.parse(seen.end)}
        height={220}
        yTitle={`${formula.name}, ${seen.unit}`}
        unit={seen.unit}
        label={`${formula.name} over the last 7 days`}
        series={[
          {
            points: seen.ts.map((t, i) => [Date.parse(t), seen.mean[i]!]),
            cls: "pv1",
            name: formula.name,
            unit: seen.unit,
          },
        ]}
      />
      <KeyValues
        cols={2}
        rows={[
          ["Values", share(seen.values, times)],
          ["Machine not running", share(seen.stopped, times)],
          ["Of the values, an input was bad", share(seen.bad, seen.values)],
          ["An input was missing", share(seen.without_input, times)],
          ["Result not possible", share(seen.impossible, times)],
        ]}
      />
      {!value && (
        <div className="fg f3">
          <Field id="cv-name" label="Tag name">
            <input
              id="cv-name"
              className="in mono"
              value={name}
              maxLength={200}
              onChange={(e) => onNames({ name: e.target.value, description })}
            />
          </Field>
          <Field id="cv-desc" label="Description">
            <input
              id="cv-desc"
              className="in"
              value={description}
              maxLength={500}
              onChange={(e) => onNames({ name, description: e.target.value })}
            />
          </Field>
          <PairField
            id="cv-range"
            label={`Range of plausible values (${seen.unit})`}
            name="Range"
            value={range}
            onChange={setRange}
          />
        </div>
      )}
      {value && (
        <p className="s13">
          All of it is calculated again.
          {value.models.length > 0 &&
            ` These models use it and are asked to retrain: ${value.models.join(", ")}.`}
        </p>
      )}
      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
      <div className="wfoot">
        <button
          className="btn btn-p"
          type="button"
          disabled={save.isPending}
          onClick={() => {
            setTried(true);
            if (!problems.length) save.mutate();
          }}
        >
          {save.isPending ? "Saving…" : value ? "Save and calculate again" : "Save"}
        </button>
      </div>
    </div>
  );
}
