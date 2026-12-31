/**
 * Addresses of earlier menus, kept so that bookmarks and e-mailed links still open. Each moves
 * to its new path, sets the parameters that choose the tab or dialog there, and keeps the rest.
 */
type Target = readonly [path: string, set?: Readonly<Record<string, string>>];

const PATHS: Readonly<Record<string, Target>> = {
  "/assets": ["/equipment"],
  "/reports": ["/performance"],
  "/coverage": ["/fleet"],
  "/setup/hierarchy": ["/setup/plant"],
  "/setup/equipment": ["/setup/plant", { view: "list" }],
  "/setup/roles": ["/setup/types", { tab: "roles" }],
  "/setup/data-quality": ["/sensors", { tab: "rules" }],
  "/setup/history/upload": ["/setup/history", { upload: "1" }],
  "/system/users": ["/admin"],
  "/system/retention": ["/admin", { tab: "retention" }],
  "/system/plant": ["/admin", { tab: "plant" }],
  "/system/audit": ["/admin", { tab: "audit" }],
  "/admin/registry": ["/setup"],
};

/** Pages that were once a tab of another page. */
const TABS: Readonly<Record<string, Readonly<Record<string, Target>>>> = {
  "/admin/registry": {
    hierarchy: ["/setup/plant"],
    types: ["/setup/types"],
    tags: ["/setup/tags"],
    unmapped: ["/setup/tags"],
    history: ["/setup/history"],
    import: ["/setup/plant", { import: "1" }],
  },
  "/admin": {
    rules: ["/sensors", { tab: "rules" }],
    ingestion: ["/system/ingestion"],
    notifications: ["/system/notifications"],
  },
  "/system/notifications": { log: ["/admin", { tab: "notification-log" }] },
};

/** Where an earlier address leads now, or null when it is not one. */
export function movedTo(pathname: string, search: string): string | null {
  const params = new URLSearchParams(search);
  const diagnostics = /^\/assets\/(\d+)\/diagnostics$/.exec(pathname);
  if (diagnostics) return `/assets/${diagnostics[1]}?tab=diagnosis`;
  const byTab = TABS[pathname]?.[params.get("tab") ?? ""];
  if (byTab) params.delete("tab");
  const target = byTab ?? PATHS[pathname];
  if (!target) return null;
  const [path, set] = target;
  for (const [key, value] of Object.entries(set ?? {})) params.set(key, value);
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}
