/** What had the focus before a dialog opened: for an item of a menu, the button of the menu. */
export function openedFrom(active: Element | null): HTMLElement | null {
  const menu = active?.closest('[role="menu"]');
  const button = menu && document.getElementById(menu.getAttribute("aria-labelledby") ?? "");
  return button ?? (active instanceof HTMLElement ? active : null);
}

const FOCUSABLE = "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled)";

/**
 * Gives the focus back after a dialog. What opened it may be gone, or go once the list is read
 * again, as the row of a record that was removed: the focus then goes to what is next to it.
 */
export function returnFocus(opener: HTMLElement | null) {
  if (!opener || opener === document.body) return;
  const around: HTMLElement[] = [];
  for (let e = opener.parentElement; e && e !== document.body; e = e.parentElement) around.push(e);
  const beside = () => {
    for (const place of around.filter((e) => e.isConnected)) {
      const next = place.querySelector<HTMLElement>(FOCUSABLE);
      if (next) return next.focus();
    }
  };
  if (!opener.isConnected) return beside();
  opener.focus();
  const gone = new MutationObserver(() => {
    if (opener.isConnected) return;
    stop();
    if (document.activeElement === document.body) beside();
  });
  const stop = () => {
    gone.disconnect();
    document.removeEventListener("focusin", stop);
  };
  gone.observe(document.body, { childList: true, subtree: true });
  document.addEventListener("focusin", stop);
}
