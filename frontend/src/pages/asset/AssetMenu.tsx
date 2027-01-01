import { useState } from "react";

import { useCan } from "../../app/permissions";
import { RowMenu } from "../../components/RowMenu";
import { RequestReviewDialog } from "../models/Reviews";
import { type Place, PlanOutageDialog } from "./OutageDialogs";

/** What can be asked for a unit or an equipment as a whole. */
export function AssetMenu({ place, modelId }: { place: Place; modelId?: number }) {
  const may = useCan();
  const [open, setOpen] = useState<"outage" | "review" | null>(null);
  return (
    <>
      <RowMenu
        of={place.code}
        actions={[
          may("plan_outage") && { label: "Plan an outage", onSelect: () => setOpen("outage") },
          modelId !== undefined &&
            may("alert_actions") && {
              label: "Request a model review",
              onSelect: () => setOpen("review"),
            },
        ]}
      />
      {open === "outage" && <PlanOutageDialog place={place} onClose={() => setOpen(null)} />}
      {open === "review" && modelId !== undefined && (
        <RequestReviewDialog modelId={modelId} asset={place.code} onClose={() => setOpen(null)} />
      )}
    </>
  );
}
