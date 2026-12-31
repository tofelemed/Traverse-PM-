/**
 * Where the user has been. A link back to a list opens it with the filters and tab it was left
 * with, and the back arrow of a page returns to the page the user came from.
 */
const searches = new Map<string, string>();
/** Page by position in the browser's history. */
const pages: string[] = [];

function position(): number {
  const state: unknown = window.history.state;
  return state && typeof state === "object" && "idx" in state && typeof state.idx === "number"
    ? state.idx
    : 0;
}

export function rememberVisit(pathname: string, search: string): void {
  searches.set(pathname, search);
  pages[position()] = pathname;
}

export function lastVisit(to: string): string {
  return to.includes("?") ? to : to + (searches.get(to) ?? "");
}

/** The page shown before `current`, and how many steps back it is; null when there is none. */
export function cameFrom(current: string): { pathname: string; steps: number } | null {
  const here = position();
  for (let i = here - 1; i >= 0; i -= 1) {
    const page = pages[i];
    if (page === undefined) return null;
    if (page !== current) return { pathname: page, steps: here - i };
  }
  return null;
}
