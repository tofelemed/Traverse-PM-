import { useSyncExternalStore } from "react";

/** The width below which the menu opens over the page (the same as in tpm.css). */
const QUERY = "(max-width: 900px)";

const media = () => (typeof window.matchMedia === "function" ? window.matchMedia(QUERY) : null);

function subscribe(changed: () => void): () => void {
  const list = media();
  list?.addEventListener("change", changed);
  return () => list?.removeEventListener("change", changed);
}

/** A tablet held upright, or a telephone. */
export function useNarrow(): boolean {
  return useSyncExternalStore(subscribe, () => media()?.matches ?? false);
}
