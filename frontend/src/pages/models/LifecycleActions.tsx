import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { changeVersion } from "../../api/models";
import type { ModelSummary } from "../../api/types";
import { useAnnounce } from "../../app/liveContext";
import { useCan } from "../../app/permissions";
import { RowMenu } from "../../components/RowMenu";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { type Choice, lifecycleChoices } from "./modelsModel";

/** Deploy, pause, resume, retire and reject, each confirmed with its consequence. */
export function LifecycleActions({
  model,
  buttons = false,
}: {
  model: ModelSummary;
  /** Shows the step that brings a version into service as a button of its own. */
  buttons?: boolean;
}) {
  const may = useCan();
  const client = useQueryClient();
  const announce = useAnnounce();
  const [choice, setChoice] = useState<Choice | null>(null);
  const change = useMutation({
    mutationFn: (c: Choice) => changeVersion(c.version.id, c.action),
    onSuccess: (_, c) => {
      announce(`${model.asset_code} / ${model.name}: ${c.label} done`);
      void client.invalidateQueries({
        predicate: (q) =>
          ["models", "assets", "fleet", "alerts", "scores"].includes(String(q.queryKey[0])),
      });
    },
  });
  const choices = may("models") ? lifecycleChoices(model) : [];
  if (!choices.length) return null;
  const asButton = (c: Choice) => buttons && (c.action === "deploy" || c.action === "resume");
  return (
    <>
      <RowMenu
        of={`${model.asset_code} / ${model.name}`}
        actions={choices
          .filter((c) => !asButton(c))
          .map((c) => ({ label: c.label, danger: c.danger, onSelect: () => setChoice(c) }))}
      />
      {choices.filter(asButton).map((c) => (
        <button key={c.action} type="button" className="btn btn-p" onClick={() => setChoice(c)}>
          {c.label}
        </button>
      ))}
      <ConfirmDialog
        open={choice !== null}
        onOpenChange={(open) => !open && setChoice(null)}
        title={choice ? `${choice.label} of ${model.asset_code} / ${model.name}?` : ""}
        consequence={choice?.consequence ?? ""}
        confirmLabel={choice?.label ?? ""}
        danger={choice?.danger}
        onConfirm={async () => {
          if (choice) await change.mutateAsync(choice);
        }}
      />
    </>
  );
}
