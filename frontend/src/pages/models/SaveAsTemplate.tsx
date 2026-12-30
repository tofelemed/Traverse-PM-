import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type AssetType, fetchAssetTypes } from "../../api/registry";
import { type TemplateDraft, fetchTemplateDraft, fetchTemplates } from "../../api/templates";
import { Dialog, Problems } from "../../components/ui";
import { TemplateEditor } from "../setup/TemplateEditor";

interface Opened {
  draft: TemplateDraft;
  type: AssetType;
  existing: string[];
}

/** "Save as template": a template proposed from this version, opened in the editor. */
export function SaveAsTemplateButton({ versionId }: { versionId: number }) {
  const [opened, setOpened] = useState<Opened | null>(null);
  const load = useMutation({
    mutationFn: async (): Promise<Opened> => {
      const draft = await fetchTemplateDraft(versionId);
      const [types, templates] = await Promise.all([
        fetchAssetTypes(),
        fetchTemplates(draft.asset_type),
      ]);
      const type = types.find((t) => t.code === draft.asset_type);
      if (!type) throw new Error(`Equipment type ${draft.asset_type} was not found.`);
      return { draft, type, existing: templates.map((t) => t.name) };
    },
    onSuccess: setOpened,
  });
  return (
    <>
      <button
        className="btn btn-s"
        type="button"
        disabled={load.isPending}
        onClick={() => load.mutate()}
      >
        Save as template
      </button>
      {load.isError && (
        <Dialog
          open
          onOpenChange={(o) => !o && load.reset()}
          title="This version cannot be saved as a template"
          footer={
            <button className="btn btn-p" type="button" onClick={() => load.reset()}>
              Close
            </button>
          }
        >
          <Problems messages={errorMessages(load.error)} />
        </Dialog>
      )}
      {opened && (
        <TemplateEditor
          type={opened.type}
          draft={opened.draft}
          existing={opened.existing}
          onClose={() => setOpened(null)}
        />
      )}
    </>
  );
}
