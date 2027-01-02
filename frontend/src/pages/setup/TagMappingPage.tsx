import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { type CalculatedValue, fetchCalculated, removeCalculated } from "../../api/calculated";
import { errorMessages } from "../../api/client";
import { fetchLatest } from "../../api/models";
import {
  ANY_QUANTITY,
  type Role,
  type Unmapped,
  changeTag,
  createTag,
  fetchSources,
  promoteUnmapped,
  removeTag,
} from "../../api/registry";
import type { Tag } from "../../api/types";
import {
  Badge,
  Dialog,
  HowTo,
  PageHeader,
  Panel,
  Pill,
  Problems,
  Empty,
} from "../../components/ui";
import { EditTagDialog } from "./EditTagDialog";
import { PairField } from "./PairField";
import { pastText } from "./calculatedModel";
import { UnitSelect } from "./UnitSelect";
import { ZoneField } from "./ZoneField";
import { type ZoneTexts, readZones, useTakesZones } from "./zoneModel";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { RowMenu } from "../../components/RowMenu";
import {
  defaultRange,
  type EquipmentSetup,
  rangeOf,
  rolesInUse,
  useEquipmentSetup,
  useUnmapped,
} from "./setupModel";
import { formatDateTime } from "../../app/format";
import { numberField } from "../../app/numbers";
import { useCan } from "../../app/permissions";
import { downloadCsv } from "../../app/csv";
import { unread } from "../../components/unread";
import { FilterSelect, FilterBar, Count, FilterCheck } from "../../components/filters";

type Choice = { kind: "tag"; tag: Tag } | { kind: "unmapped"; item: Unmapped };

/** Pick the tag that fills one role: a tag already on the equipment, or one arriving unregistered. */
function ChooseTagDialog({
  row,
  role,
  unmapped,
  onClose,
}: {
  row: EquipmentSetup;
  role: Role;
  unmapped: Unmapped[];
  onClose: () => void;
}) {
  const client = useQueryClient();
  const free = row.tags.filter((t) => !t.role);
  const [value, setValue] = useState("");
  const [unit, setUnit] = useState(role.unit);
  const d = defaultRange(role.unit);
  const [lo, setLo] = useState(String(d[0]));
  const [hi, setHi] = useState(String(d[1]));
  const choices: Choice[] = [
    ...free.map((tag) => ({ kind: "tag" as const, tag })),
    ...unmapped.map((item) => ({ kind: "unmapped" as const, item })),
  ];
  const chosen = choices.find(
    (c) =>
      (c.kind === "tag" ? `t:${c.tag.id}` : `u:${c.item.source}/${c.item.source_name}`) === value,
  );
  const problems: string[] = [];
  const range = chosen?.kind === "unmapped" ? rangeOf([lo, hi], problems) : null;
  const save = useMutation({
    mutationFn: async () => {
      if (!chosen) return;
      if (chosen.kind === "tag") await changeTag(chosen.tag.id, { role: role.code });
      else
        await promoteUnmapped({
          source: chosen.item.source,
          source_name: chosen.item.source_name,
          asset: row.node.code,
          unit,
          range_lo: range![0],
          range_hi: range![1],
          interval_s: 60,
          description: role.name,
          role: role.code,
        });
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["tags"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Tag for ${role.name}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={!chosen || problems.length > 0 || save.isPending}
            onClick={() => save.mutate()}
          >
            Map tag
          </button>
        </>
      }
    >
      <p className="sec s13">
        {row.node.code} {row.node.name}. Choose the tag that measures {role.name.toLowerCase()}
        {role.quantity !== ANY_QUANTITY && ` (${role.unit})`}.
      </p>
      <div className="fld">
        <label htmlFor="ct-tag">Tag</label>
        <select
          id="ct-tag"
          className="sl mono"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        >
          <option value="">Choose a tag</option>
          {free.length > 0 && (
            <optgroup label="On this equipment, no role yet">
              {free.map((t) => (
                <option key={t.id} value={`t:${t.id}`}>
                  {t.source_name}
                </option>
              ))}
            </optgroup>
          )}
          {unmapped.length > 0 && (
            <optgroup label="Arriving but not registered">
              {unmapped.map((u) => (
                <option
                  key={`${u.source}/${u.source_name}`}
                  value={`u:${u.source}/${u.source_name}`}
                >
                  {u.source_name}
                </option>
              ))}
            </optgroup>
          )}
        </select>
      </div>
      {chosen?.kind === "unmapped" && (
        <div className="fg">
          {role.quantity === ANY_QUANTITY && (
            <div className="fld">
              <label htmlFor="ct-u">Unit</label>
              <UnitSelect id="ct-u" value={unit} onChange={setUnit} />
            </div>
          )}
          <PairField
            id="ct-lo"
            label={`Instrument range (${unit})`}
            name="Range"
            value={[lo, hi]}
            onChange={([a, b]) => {
              setLo(a);
              setHi(b);
            }}
          />
        </div>
      )}
      {choices.length === 0 && <p className="sec s13">No free tags. Register the tag first.</p>}
      <Problems messages={problems} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

/**
 * Register a tag and give it an equipment and role: one that already arrives without being
 * known (`item`), or a new one before its data comes.
 */
export function RegisterDialog({
  item,
  rows,
  onClose,
}: {
  item: Unmapped | null;
  rows: EquipmentSetup[];
  onClose: () => void;
}) {
  const client = useQueryClient();
  const sources = useQuery({
    queryKey: ["sources"],
    queryFn: ({ signal }) => fetchSources(signal),
    enabled: !item,
  });
  const [source, setSource] = useState("");
  const [sourceName, setSourceName] = useState("");
  const [intervalText, setIntervalText] = useState("60");
  const [asset, setAsset] = useState("");
  const [roleCode, setRoleCode] = useState("");
  const row = rows.find((r) => r.node.code === asset);
  const role = row?.type?.roles.find((r) => r.code === roleCode);
  const [unit, setUnit] = useState("");
  const [span, setSpan] = useState<[string, string]>(["0", "100"]);
  const [description, setDescription] = useState("");
  const pickRole = (code: string) => {
    setRoleCode(code);
    const r = row?.type?.roles.find((x) => x.code === code);
    if (r) {
      const d = defaultRange(r.unit);
      setUnit(r.unit);
      setSpan([String(d[0]), String(d[1])]);
      setDescription(r.name);
    }
  };
  const problems: string[] = [];
  const range = rangeOf(span, problems);
  const [alarm, setAlarm] = useState<[string, string]>(["", ""]);
  const [trip, setTrip] = useState<[string, string]>(["", ""]);
  const [zones, setZones] = useState<ZoneTexts>(["", "", ""]);
  const takesZones = useTakesZones(roleCode || null, unit.trim());
  const limits = {
    alarm_lo: numberField(alarm[0], "alarm low", problems, true),
    alarm_hi: numberField(alarm[1], "alarm high", problems, true),
    trip_lo: numberField(trip[0], "trip low", problems, true),
    trip_hi: numberField(trip[1], "trip high", problems, true),
    ...readZones(takesZones ? zones : ["", "", ""], problems),
  };
  const intervalS = item ? 60 : numberField(intervalText, "sample interval", problems);
  if (!item && !source) problems.push("Choose the gateway source.");
  if (!item && !sourceName.trim()) problems.push("Give the tag name as the gateway sends it.");
  if (!asset) problems.push("Choose the equipment.");
  if (!unit.trim()) problems.push("Give the unit.");
  if (intervalS !== null && (intervalS < 1 || !Number.isInteger(intervalS)))
    problems.push("The sample interval is a whole number of seconds, at least 1.");
  const [tried, setTried] = useState(false);
  const save = useMutation({
    mutationFn: () => {
      const tag = {
        source: item?.source ?? source,
        source_name: item?.source_name ?? sourceName.trim(),
        asset,
        unit: unit.trim() || role?.unit || "",
        range_lo: range![0],
        range_hi: range![1],
        interval_s: intervalS!,
        description,
        ...limits,
        role: roleCode || null,
      };
      return item ? promoteUnmapped(tag) : createTag(tag);
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["tags"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={item ? "Register and map a tag" : "Register a tag"}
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
            Register tag
          </button>
        </>
      }
    >
      {item && (
        <p className="s13">
          <span className="mono">{item.source_name}</span>{" "}
          <span className="sec">
            from {item.source}, {item.count.toLocaleString()} samples
          </span>
        </p>
      )}
      <div className="fg">
        {!item && (
          <>
            <div className="fld">
              <label htmlFor="rg-s">Gateway source</label>
              <select
                id="rg-s"
                className="sl"
                value={source}
                onChange={(e) => setSource(e.target.value)}
              >
                <option value="">{sources.isLoading ? "Loading…" : "Choose source"}</option>
                {(sources.data ?? []).map((g) => (
                  <option key={g.code} value={g.code}>
                    {g.code} {g.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="fld">
              <label htmlFor="rg-n">Tag name, as the gateway sends it</label>
              <input
                id="rg-n"
                className="in mono"
                value={sourceName}
                maxLength={200}
                onChange={(e) => setSourceName(e.target.value)}
              />
            </div>
          </>
        )}
        <div className="fld">
          <label htmlFor="rg-a">Equipment</label>
          <select
            id="rg-a"
            className="sl"
            value={asset}
            onChange={(e) => {
              setAsset(e.target.value);
              setRoleCode("");
            }}
          >
            <option value="">Choose equipment</option>
            {rows.map((r) => (
              <option key={r.node.code} value={r.node.code}>
                {r.node.code} {r.node.name}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="rg-r">Role</label>
          <select
            id="rg-r"
            className="sl"
            value={roleCode}
            disabled={!row}
            onChange={(e) => pickRole(e.target.value)}
          >
            <option value="">No role</option>
            {(row?.type?.roles ?? []).map((r) => (
              <option key={r.code} value={r.code}>
                {r.name}
              </option>
            ))}
          </select>
        </div>
        <div className="fld span2">
          <label htmlFor="rg-d">Description</label>
          <input
            id="rg-d"
            className="in"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        <div className="fld">
          <label htmlFor="rg-u">Unit</label>
          <UnitSelect id="rg-u" value={unit} onChange={setUnit} />
        </div>
        <PairField
          id="rg-lo"
          label="Instrument range"
          name="Range"
          value={span}
          onChange={setSpan}
        />
        <PairField
          id="rg-alo"
          label="DCS alarm limits"
          name="Alarm"
          value={alarm}
          onChange={setAlarm}
          placeholder="None"
        />
        <PairField
          id="rg-tlo"
          label="Trip limits"
          name="Trip"
          value={trip}
          onChange={setTrip}
          placeholder="None"
        />
        {takesZones && <ZoneField id="rg-z" unit={unit.trim()} value={zones} onChange={setZones} />}
        {!item && (
          <div className="fld">
            <label htmlFor="rg-i">Sample interval (s)</label>
            <input
              id="rg-i"
              className="in num"
              inputMode="numeric"
              value={intervalText}
              onChange={(e) => setIntervalText(e.target.value)}
            />
          </div>
        )}
      </div>
      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

/** "low 5, high 95, trip 110 °C", "zones 2 / 4 / 7 mm/s", "—". */
function limitsText(t: Tag): string {
  const both = t.trip_lo !== null && t.trip_hi !== null;
  const zones = [t.zone_ab, t.zone_bc, t.zone_cd];
  const parts = [
    t.trip_lo !== null ? `trip ${both ? "low " : ""}${t.trip_lo}` : null,
    t.alarm_lo !== null ? `low ${t.alarm_lo}` : null,
    t.alarm_hi !== null ? `high ${t.alarm_hi}` : null,
    t.trip_hi !== null ? `trip ${both ? "high " : ""}${t.trip_hi}` : null,
    zones.some((v) => v !== null) ? `zones ${zones.map((v) => v ?? "–").join(" / ")}` : null,
  ].filter(Boolean);
  return parts.length ? `${parts.join(", ")} ${t.unit}` : "—";
}

/** What a calculated value is made of, and how far its past has got. */
function MadeFrom({ value }: { value: CalculatedValue }) {
  const names = Object.values(value.inputs).map((i) => i.source_name ?? "a tag you may not see");
  const past = pastText(value.past);
  return (
    <div className="meta" style={{ whiteSpace: "normal" }}>
      {value.formula_name} from {names.join(", ")}
      {past && (
        <>
          {". "}
          <span
            className={value.past?.error ? "t-danger" : undefined}
            title={value.past?.error ?? undefined}
          >
            {past}
          </span>
        </>
      )}
    </div>
  );
}

const PROGRESS_MS = 3000;

export function TagMappingPage() {
  const editable = useCan()("registry");
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { rows, reads, tags } = useEquipmentSetup();
  const unmapped = useUnmapped();
  const [missing, setMissing] = useState(false);
  const [everyRole, setEveryRole] = useState(false);
  const [choose, setChoose] = useState<Role | null>(null);
  const [register, setRegister] = useState<Unmapped | "new" | null>(null);
  const client = useQueryClient();
  const [editing, setEditing] = useState<Tag | null>(null);
  const [removing, setRemoving] = useState<Tag | null>(null);
  const selectedId = Number(params.get("asset")) || rows[0]?.node.id;
  const row = rows.find((r) => r.node.id === selectedId) ?? rows[0];
  const latest = useQuery({
    queryKey: ["models", row?.model?.id, "latest"],
    queryFn: ({ signal }) => fetchLatest(row!.model!.id, null, signal),
    enabled: !!row?.model?.in_service,
  });
  const calculated = useQuery({
    queryKey: ["calculated-values", row?.node.code],
    queryFn: ({ signal }) => fetchCalculated(row!.node.code, signal),
    enabled: !!row?.tags.some((t) => t.calculated),
    refetchInterval: (q) =>
      q.state.data?.some((v) => v.past && v.past.status !== "failed") ? PROGRESS_MS : false,
  });
  const unreadYet = unread(editable ? [...reads, unmapped] : reads);
  if (unreadYet) return unreadYet;

  const allTags = tags.data ?? [];
  const value = (tagId: number) => {
    const s = latest.data?.sensors.find((x) => x.tag_id === tagId);
    return s?.actual == null ? "—" : `${s.actual.toFixed(1)} ${s.unit}`;
  };
  const exportCsv = () =>
    downloadCsv("tag-mapping.csv", [
      [
        "Equipment",
        "Tag",
        "Source",
        "Role",
        "Unit",
        "Range low",
        "Range high",
        "Alarm low",
        "Alarm high",
        "Trip low",
        "Trip high",
        "Zone A/B",
        "Zone B/C",
        "Zone C/D",
        "Description",
      ],
      ...allTags.map((t) => [
        t.asset_code,
        t.source_name,
        t.source,
        t.role ?? "",
        t.unit,
        t.range_lo,
        t.range_hi,
        t.alarm_lo ?? "",
        t.alarm_hi ?? "",
        t.trip_lo ?? "",
        t.trip_hi ?? "",
        t.zone_ab ?? "",
        t.zone_bc ?? "",
        t.zone_cd ?? "",
        t.description,
      ]),
    ]);
  const pick = (id: number) => {
    params.set("asset", String(id));
    setParams(params, { replace: true });
  };
  const roles = row?.type?.roles ?? [];
  const required = new Set(row?.template?.required_roles ?? []);
  const extra = row ? row.tags.filter((t) => !t.role || !roles.some((r) => r.code === t.role)) : [];
  const inUse = row ? rolesInUse(row) : roles;
  const spare = roles.length - inUse.length;
  const listed = everyRole ? roles : inUse;
  const waiting = unmapped.data ?? [];
  const menu = (t: Tag) => (
    <RowMenu
      of={t.source_name}
      actions={[
        t.calculated && {
          label: "Change the calculation",
          onSelect: () => void navigate(`/setup/tags/calculated?asset=${t.asset_id}&tag=${t.id}`),
        },
        // History and the sensors of a model belong to the record: such a tag stays. What was
        // calculated can be calculated again.
        (t.calculated || !t.has_history) && {
          label: "Remove",
          danger: true,
          onSelect: () => setRemoving(t),
        },
      ]}
    />
  );
  const tagName = (t: Tag) => {
    const made = calculated.data?.find((v) => v.tag.id === t.id);
    return (
      <>
        {editable ? (
          <button
            type="button"
            className="idc"
            aria-label={`Edit tag ${t.source_name}`}
            onClick={() => setEditing(t)}
          >
            {t.source_name}
          </button>
        ) : (
          t.source_name
        )}
        {t.calculated && (
          <>
            {" "}
            <Badge>Calculated</Badge>
          </>
        )}
        {made && <MadeFrom value={made} />}
      </>
    );
  };

  return (
    <>
      <PageHeader
        title="Tags and mapping"
        actions={
          <>
            <HowTo title="Roles and tags">
              A role is the position a sensor measures, such as drive-end bearing temperature.
              Required roles must be mapped before a model can be trained.
            </HowTo>
            <button className="btn btn-s" type="button" onClick={exportCsv}>
              Export mapping
            </button>
            {editable && (
              <>
                <button className="btn btn-s" type="button" onClick={() => setRegister("new")}>
                  Register a tag
                </button>
                <Link
                  className="btn btn-s"
                  to={`/setup/tags/calculated${row ? `?asset=${row.node.id}` : ""}`}
                >
                  Add a calculated value
                </Link>
                <Link className="btn btn-s" to="/setup/plant?import=1">
                  Import workbook
                </Link>
              </>
            )}
          </>
        }
      />
      {waiting.length > 0 && (
        <Panel title={`Arriving but not registered (${waiting.length})`}>
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Tag</th>
                  <th>Source</th>
                  <th>First seen</th>
                  <th className="num">Samples</th>
                  {editable && <th aria-label="Actions" />}
                </tr>
              </thead>
              <tbody>
                {waiting.map((u) => (
                  <tr key={`${u.source}/${u.source_name}`}>
                    <td>
                      <b>{u.source_name}</b>
                    </td>
                    <td>{u.source}</td>
                    <td>{formatDateTime(new Date(u.first_seen))}</td>
                    <td className="num">{u.count.toLocaleString()}</td>
                    {editable && (
                      <td className="r">
                        <button className="btn btn-s" type="button" onClick={() => setRegister(u)}>
                          Register and map
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
      <Panel>
        <FilterBar
          end={
            <Count
              shown={allTags.filter((t) => t.role).length}
              of={allTags.length}
              what="tags mapped"
            />
          }
        >
          <FilterSelect
            label="Equipment"
            wide
            all={null}
            value={row ? String(row.node.id) : ""}
            options={rows
              .filter((r) => !missing || r.missingRequired.length > 0 || r === row)
              .map((r) => ({
                value: String(r.node.id),
                label: `${r.node.code} (${r.rolesMapped} of ${r.rolesTotal})`,
              }))}
            onChange={(v) => pick(Number(v))}
          />
          <FilterCheck
            label="Only with a required role missing"
            checked={missing}
            onChange={setMissing}
          />
          {row?.type && (
            <Link className="s13" to={`/setup/types?type=${row.type.code}`}>
              Roles of a {row.type.name.toLowerCase()}
            </Link>
          )}
        </FilterBar>
        {roles.length === 0 && extra.length === 0 ? (
          <Empty>This equipment has no type. Set it in the plant tree.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Role</th>
                  <th>Required</th>
                  <th>Tag</th>
                  <th className="num">Latest value</th>
                  <th>Limits</th>
                  {editable && <th aria-label="Actions" />}
                </tr>
              </thead>
              <tbody>
                {listed.map((r) => {
                  const tag = row!.tags.find((t) => t.role === r.code);
                  const req = required.has(r.code);
                  return (
                    <tr key={r.code}>
                      <td>{r.name}</td>
                      <td>{req ? "Yes" : ""}</td>
                      <td>
                        {tag ? (
                          tagName(tag)
                        ) : (
                          <span className="acts">
                            <Pill tone={req ? "warning" : "unknown"}>
                              {req ? "Required, missing" : "Not mapped"}
                            </Pill>
                            {editable && (
                              <button
                                className="btn btn-s"
                                type="button"
                                onClick={() => setChoose(r)}
                              >
                                Choose tag
                              </button>
                            )}
                          </span>
                        )}
                      </td>
                      <td className="num">{tag ? value(tag.id) : "—"}</td>
                      <td>{tag ? limitsText(tag) : "—"}</td>
                      {editable && <td className="r">{tag && menu(tag)}</td>}
                    </tr>
                  );
                })}
                {extra.map((t) => (
                  <tr key={t.id}>
                    <td className="sec">{t.description || "No role"}</td>
                    <td />
                    <td>{tagName(t)}</td>
                    <td className="num">{value(t.id)}</td>
                    <td>{limitsText(t)}</td>
                    {editable && <td className="r">{menu(t)}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {spare > 0 && (
          <div className="more">
            <button className="btn btn-s" type="button" onClick={() => setEveryRole(!everyRole)}>
              {everyRole
                ? "Hide optional roles"
                : `Show ${spare} optional role${spare === 1 ? "" : "s"}`}
            </button>
          </div>
        )}
      </Panel>
      {choose && row && (
        <ChooseTagDialog
          row={row}
          role={choose}
          unmapped={waiting}
          onClose={() => setChoose(null)}
        />
      )}
      {register && (
        <RegisterDialog
          item={register === "new" ? null : register}
          rows={rows}
          onClose={() => setRegister(null)}
        />
      )}
      {removing && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setRemoving(null)}
          title={`Remove ${removing.source_name}?`}
          consequence={
            removing.calculated
              ? "All its calculated values are deleted."
              : "Samples with this name are not stored until it is registered again."
          }
          confirmLabel="Remove"
          onConfirm={async () => {
            await (removing.calculated ? removeCalculated : removeTag)(removing.id);
            void client.invalidateQueries({ queryKey: ["calculated-values"] });
            await client.invalidateQueries({ queryKey: ["tags"] });
            void client.invalidateQueries({ queryKey: ["sensors"] });
          }}
        />
      )}
      {editing && <EditTagDialog tag={editing} onClose={() => setEditing(null)} />}
    </>
  );
}
