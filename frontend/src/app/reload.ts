const KEY = "pmp.reloaded";

export const browser = { reload: () => window.location.reload() };

/** A page's file is missing: the server was upgraded while this tab was open. */
export function isMissingFile(error: unknown): boolean {
  return (
    error instanceof Error &&
    /dynamically imported module|module script failed|preload CSS/i.test(error.message)
  );
}

/** Whether the page may reload by itself: once, so that a file that stays missing is reported
 * instead of reloading for ever. */
export function mayReload(now = Date.now()): boolean {
  try {
    const last = Number(sessionStorage.getItem(KEY) ?? 0);
    // The same failure drawn twice in a row (React's strict mode) is one failure.
    if (now - last < 60_000 && now - last > 1_000) return false;
    sessionStorage.setItem(KEY, String(now));
    return true;
  } catch {
    return false; // storage blocked: a loop could not be told apart
  }
}
