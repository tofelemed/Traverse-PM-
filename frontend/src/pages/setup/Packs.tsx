import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type EquipmentPack, type PackReport, exportPack, importPack } from "../../api/packs";
import { Dialog, Pill, Problems } from "../../components/ui";

const SECTION: Record<string, string> = {
  type: "Equipment type",
  role: "Role",
  template: "Model template",
  failure_mode: "Failure mode",
  dq_rule: "Data-quality rule",
};

const ACTION = {
  created: "New",
  updated: "Changed",
  unchanged: "Unchanged",
  refused: "Refused",
} as const;

const TONE = {
  created: "success",
  updated: "info",
  unchanged: "unknown",
  refused: "danger",
} as const;

/** "Export pack": the type with its roles, templates, failure modes and rules, as a file. */
export function ExportPackButton({ type }: { type: string }) {
  const save = useMutation({
    mutationFn: () => exportPack(type),
    onSuccess: (pack) => {
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(pack, null, 2)], { type: "application/json" }),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = `${type}.pack.json`;
      a.click();
      URL.revokeObjectURL(url);
    },
  });
  return (
    <button
      className="btn btn-s btn-sm"
      type="button"
      disabled={save.isPending}
      title={save.isError ? errorMessages(save.error).join(" ") : undefined}
      onClick={() => save.mutate()}
    >
      Export pack
    </button>
  );
}

function ReportTable({ report }: { report: PackReport }) {
  return (
    <div className="tw">
      <table className="tb">
        <thead>
          <tr>
            <th>What</th>
            <th>Item</th>
            <th>Change</th>
          </tr>
        </thead>
        <tbody>
          {report.items.map((i) => (
            <tr key={`${i.section}:${i.item}`}>
              <td>{SECTION[i.section] ?? i.section}</td>
              <td className="mono">{i.item}</td>
              <td style={{ whiteSpace: "normal" }}>
                <Pill tone={TONE[i.action]}>{ACTION[i.action]}</Pill>
                {i.problem && <div className="meta">{i.problem}</div>}
                {(i.changes ?? []).length > 0 && (
                  <ul className="meta" style={{ margin: "4px 0 0", paddingLeft: 16 }}>
                    {i.changes!.map((c) => (
                      <li key={c}>{c}</li>
                    ))}
                  </ul>
                )}
                {i.reaches && <div className="meta">Reaches {i.reaches}.</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Import a pack: read the file, check it (nothing is saved), then import it. The import is
 * all or nothing: a refused item stops it.
 */
export function ImportPackDialog({
  onClose,
  onImported,
}: {
  onClose: () => void;
  onImported?: (type: string) => void;
}) {
  const [pack, setPack] = useState<EquipmentPack | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const client = useQueryClient();
  const check = useMutation({ mutationFn: (p: EquipmentPack) => importPack(p, true) });
  const save = useMutation({
    mutationFn: () => importPack(pack!, false),
    onSuccess: async (report) => {
      if (!report.imported) return;
      await Promise.all(
        [["asset-types"], ["templates"], ["model-templates"], ["library"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      );
      onImported?.(report.asset_type);
      onClose();
    },
  });
  const report = save.data ?? check.data;
  const refused = report?.items.filter((i) => i.action === "refused").length ?? 0;
  const changes = report?.items.filter((i) => i.action !== "unchanged").length ?? 0;

  const read = async (file: File | null) => {
    setPack(null);
    setReadError(null);
    check.reset();
    save.reset();
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text()) as EquipmentPack;
      setPack(parsed);
      check.mutate(parsed);
    } catch {
      setReadError(`${file.name} is not a pack file (JSON).`);
    }
  };

  return (
    <Dialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title="Import an equipment pack"
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={!check.data || refused > 0 || changes === 0 || save.isPending}
            onClick={() => save.mutate()}
          >
            Import
          </button>
        </>
      }
    >
      <p className="sec s13">
        A pack is exported from Equipment types and roles at another site. It brings the type, its
        roles, model templates, failure modes and role-level data-quality rules. The file is checked
        first; nothing is saved until you import it.
      </p>
      <div className="fld">
        <label htmlFor="pk-f">Pack file (.json)</label>
        <input
          id="pk-f"
          className="in"
          type="file"
          accept=".json,application/json"
          style={{ paddingTop: 7 }}
          onChange={(e) => void read(e.target.files?.[0] ?? null)}
        />
      </div>
      {readError && <Problems messages={[readError]} />}
      {check.isPending && <p className="sec s13">Checking the pack…</p>}
      {report && (
        <>
          <p className="s13" style={{ margin: 0 }}>
            {refused > 0
              ? `${refused} item${refused === 1 ? " is" : "s are"} refused, so nothing can be imported. Fix the pack, or the registry, and choose the file again.`
              : changes === 0
                ? `Everything in this pack is already here, as it is. Nothing to import.`
                : `Importing makes ${changes} change${changes === 1 ? "" : "s"} for ${report.asset_type}.`}
          </p>
          <ReportTable report={report} />
        </>
      )}
      <Problems messages={check.isError ? errorMessages(check.error) : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
