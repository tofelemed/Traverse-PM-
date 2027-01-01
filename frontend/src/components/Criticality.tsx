import * as Popover from "@radix-ui/react-popover";
import { useEffect, useId, useRef, useState } from "react";

import type { CriticalityBasis } from "../api/types";
import { criticalityReason } from "../app/criticality";
import { UNCLASSIFIED } from "../app/words";
import { Badge } from "./ui";

const LEAVE_MS = 150; // time to move the pointer from the badge onto the text

/** The class of a piece of equipment; where a reason is recorded, hover and focus tell it. */
export function Criticality({
  of,
}: {
  of: { criticality: string | null; criticality_basis?: CriticalityBasis | null };
}) {
  const [open, setOpen] = useState(false);
  const leaving = useRef<number>(undefined);
  const id = useId();
  useEffect(() => () => window.clearTimeout(leaving.current), []);
  if (!of.criticality) return <span className="sec">{UNCLASSIFIED}</span>;
  const why = of.criticality_basis && criticalityReason(of.criticality_basis);
  if (!why) return <Badge>{of.criticality}</Badge>;
  const show = () => {
    window.clearTimeout(leaving.current);
    setOpen(true);
  };
  const leave = () => {
    leaving.current = window.setTimeout(() => setOpen(false), LEAVE_MS);
  };
  const stay = (e: Event) => e.preventDefault();
  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Anchor asChild>
        <button
          type="button"
          className="bdg why"
          aria-label={`Criticality ${of.criticality}`}
          aria-describedby={id}
          onMouseEnter={show}
          onMouseLeave={leave}
          onFocus={show}
          onBlur={() => setOpen(false)}
          onClick={show}
        >
          {of.criticality}
        </button>
      </Popover.Anchor>
      <span id={id} hidden>
        {why}
      </span>
      <Popover.Portal>
        <Popover.Content
          className="tt"
          role="tooltip"
          side="right"
          sideOffset={4}
          onMouseEnter={show}
          onMouseLeave={leave}
          onOpenAutoFocus={stay}
          onCloseAutoFocus={stay}
        >
          {why}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
