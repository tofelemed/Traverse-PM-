import { useEffect } from "react";
import { type Blocker, type BlockerFunction, useBlocker } from "react-router-dom";

/**
 * While it is mounted, closing or reloading the browser tab asks first, and so does leaving the
 * page inside the app where `blocks` says so. The caller shows the question and then calls
 * `reset` or `proceed`. Only one may be mounted at a time: mount it once something is unsaved.
 */
export function useLeaveGuard(blocks: BlockerFunction): Blocker {
  const blocker = useBlocker(blocks);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);
  return blocker;
}

/** Another page or tab, not a place on the same one. */
export const leaves: BlockerFunction = ({ currentLocation, nextLocation }) =>
  currentLocation.pathname !== nextLocation.pathname ||
  currentLocation.search !== nextLocation.search;
