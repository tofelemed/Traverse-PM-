import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { errorMessages } from "../../api/client";
import { type LibraryImportReport, importLibrary } from "../../api/diagnostics";
import { Badge, Dialog, Problems } from "../../components/ui";

const TONE = { created: "success", updated: "info", unchanged: null, refused: "danger" } as const;

/**
 * Import a failure-mode library file (UC-16): every type's modes at once. The file is
 * checked first and each mode reported as created, updated, unchanged or refused; it can be
 * imported only when no mode is refused, and then all of it is saved, or nothing.
 */
export function LibraryImportDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const inputId = useId();
  const [data, setData] = useState<unknown>(null);
  const [unreadable, setUnreadable] = useState<string | null>(null);
  const [report, setReport] = useState<LibraryImportReport | null>(null);
  const run = useMutation({
    mutationFn: (preview: boolean) => importLibrary(data, preview),
    onSuccess: (result) => {
      setReport(result);
      if (result.imported) void client.invalidateQueries({ queryKey: ["library"] });
    },
  });
  const refused = report?.items.filter((i) => i.action === "refused").length ?? 0;
  const checked = report?.preview === true && refused === 0;

  async function choose(file: File | undefined) {
    setReport(null);
    setData(null);
    setUnreadable(null);
    run.reset();
    if (!file) return;
    try {
      setData(JSON.parse(await file.text()));
    } catch {
      setUnreadable(`${file.name} is not a JSON file.`);
    }
  }

  return (
    <Dialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      keepsTyping={!report?.imported}
      title="Import a failure-mode library"
      description="A library file exported from a PMP site. Modes are matched by equipment type and code."
      footer={
        report?.imported ? (
          <button className="btn btn-p" type="button" onClick={onClose}>
            Done
          </button>
        ) : (
          <>
            <button className="btn btn-s" type="button" onClick={onClose}>
              Cancel
            </button>
            <button
              className="btn btn-s"
              type="button"
              disabled={data === null || run.isPending}
              onClick={() => run.mutate(true)}
            >
              Check
            </button>
            <button
              className="btn btn-p"
              type="button"
              disabled={!checked || run.isPending}
              onClick={() => run.mutate(false)}
            >
              Import
            </button>
          </>
        )
      }
    >
      <div className="fld">
        <label htmlFor={inputId}>Library file (.json)</label>
        <input
          id={inputId}
          className="in"
          type="file"
          accept=".json,application/json"
          onChange={(e) => void choose(e.target.files?.[0])}
        />
      </div>
      <Problems
        messages={[
          ...(unreadable ? [unreadable] : []),
          ...(run.isError ? errorMessages(run.error) : []),
        ]}
      />
      {report && (
        <>
          <p role="status" className="s13">
            <b>
              {report.imported
                ? "Imported."
                : refused
                  ? `Rejected: ${refused} mode${refused === 1 ? "" : "s"} refused. Nothing was saved.`
                  : "Valid. Nothing has been saved yet."}
            </b>
          </p>
          <div className="tw">
            <table className="tb">
              <caption className="sr">Failure modes in the file</caption>
              <thead>
                <tr>
                  <th scope="col">Equipment type</th>
                  <th scope="col">Code</th>
                  <th scope="col">Result</th>
                  <th scope="col">Problem</th>
                </tr>
              </thead>
              <tbody>
                {report.items.map((i, n) => (
                  <tr key={n}>
                    <td className="mono">{i.asset_type}</td>
                    <td className="mono">{i.code}</td>
                    <td>
                      <Badge tone={TONE[i.action]}>{i.action}</Badge>
                    </td>
                    <td style={{ whiteSpace: "normal" }}>{i.problem}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Dialog>
  );
}
