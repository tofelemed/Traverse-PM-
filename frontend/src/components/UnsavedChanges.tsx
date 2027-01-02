import { useRef } from "react";

import { leaves, useLeaveGuard } from "../app/useLeaveGuard";
import { ConfirmDialog } from "./ConfirmDialog";

/**
 * PDS §6: leaving a form with unsaved changes asks first, both for a link inside the app
 * (another screen or tab) and for closing or reloading the browser tab.
 */
export function UnsavedChanges({ dirty }: { dirty: boolean }) {
  return dirty ? <Guard /> : null;
}

function Guard() {
  const blocker = useLeaveGuard(leaves);
  const leaving = useRef(false);
  return (
    <ConfirmDialog
      open={blocker.state === "blocked"}
      onOpenChange={(open) => {
        if (open) return;
        if (!leaving.current && blocker.state === "blocked") blocker.reset();
        leaving.current = false;
      }}
      title="Leave without saving?"
      consequence="Your changes will be lost."
      confirmLabel="Leave"
      danger
      onConfirm={() => {
        leaving.current = true;
        if (blocker.state === "blocked") blocker.proceed();
      }}
    />
  );
}
