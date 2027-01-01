import type { Permission, User } from "../api/auth";

/**
 * The route table. Every screen belongs to one side-bar entry (`nav`), and every screen state
 * that matters lives in the URL so notifications and case records open the exact view.
 */

export type NavKey =
  | "ov"
  | "un"
  | "eq"
  | "al"
  | "se"
  | "ap"
  | "ca"
  | "pf"
  | "mo"
  | "ra"
  | "fm"
  | "cf"
  | "pe"
  | "at"
  | "tg"
  | "hd"
  | "ig"
  | "ad";

export interface Screen {
  id: string;
  path: string; // React Router pattern
  title: string;
  nav: NavKey | null; // null: opened from the user menu
  /** The server refuses this screen's data or its purpose without this permission. */
  needs?: Permission;
}

export const SCREENS: readonly Screen[] = [
  { id: "overview", path: "/fleet", title: "Overview", nav: "ov" },
  { id: "units", path: "/units", title: "Units", nav: "un" },
  { id: "unit", path: "/units/:assetId", title: "Unit", nav: "un" },
  { id: "equipment", path: "/equipment", title: "Equipment", nav: "eq" },
  { id: "analysis", path: "/assets/:assetId", title: "Equipment", nav: "eq" },
  { id: "alerts", path: "/alerts", title: "Alerts", nav: "al" },
  { id: "sensors", path: "/sensors", title: "Sensor health", nav: "se" },
  { id: "actions", path: "/actions", title: "Action plan", nav: "ap" },
  { id: "cases", path: "/cases", title: "Cases", nav: "ca" },
  { id: "case", path: "/cases/:caseId", title: "Case", nav: "ca" },
  { id: "performance", path: "/performance", title: "Performance", nav: "pf" },
  { id: "models", path: "/models", title: "Models", nav: "mo" },
  {
    id: "builder",
    path: "/models/:modelId/build/:step",
    title: "New model",
    nav: "mo",
    needs: "models",
  },
  { id: "version", path: "/models/:modelId/versions/:version", title: "Model version", nav: "mo" },
  { id: "queue", path: "/reviews", title: "Reviews and approvals", nav: "ra" },
  { id: "library", path: "/library", title: "Failure modes", nav: "fm" },
  { id: "setup", path: "/setup", title: "Setup checklist", nav: "cf" },
  { id: "plant", path: "/setup/plant", title: "Plant and equipment", nav: "pe" },
  {
    id: "add-equipment",
    path: "/setup/equipment/new",
    title: "Add equipment",
    nav: "pe",
    needs: "registry",
  },
  { id: "types", path: "/setup/types", title: "Equipment library", nav: "at" },
  { id: "tags", path: "/setup/tags", title: "Tags and mapping", nav: "tg" },
  {
    id: "calculated",
    path: "/setup/tags/calculated",
    title: "Calculated value",
    nav: "tg",
    needs: "registry",
  },
  {
    id: "history",
    path: "/setup/history",
    title: "Historical data",
    nav: "hd",
    needs: "registry",
  },
  { id: "live", path: "/system/ingestion", title: "Live data", nav: "ig", needs: "registry" },
  { id: "admin", path: "/admin", title: "Administration", nav: "ad", needs: "administration" },
  { id: "notifications", path: "/system/notifications", title: "My notifications", nav: null },
];

export interface NavLink {
  key: NavKey;
  label: string;
  to: string;
  icon: string; // SVG path data, 24 x 24
}

/** A module: one question of the condition-monitoring sequence (ISO 13374, ISO 17359). */
export interface NavGroup {
  label: string;
  /** The roles whose work it is. Others can still open its pages from a link, where they may. */
  roles: readonly string[];
  links: NavLink[];
}

const READERS = ["viewer", "manager", "analyst", "maintenance", "model_engineer", "administrator"];
const EVERYONE = [...READERS, "operator"];

export const NAV: readonly NavGroup[] = [
  {
    label: "Monitor",
    roles: EVERYONE,
    links: [
      {
        key: "ov",
        label: "Overview",
        to: "/fleet",
        icon: "M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z",
      },
      {
        key: "un",
        label: "Units",
        to: "/units",
        icon: "M3 20h18M5 20V9l4-3v14M9 20V6l6 4v10M15 20v-8l4 2v6",
      },
      { key: "eq", label: "Equipment", to: "/equipment", icon: "M4 8h16v11H4zM8 8V5h8v3M4 13h16" },
      { key: "al", label: "Alerts", to: "/alerts", icon: "M12 3l9 16H3zM12 10v4M12 17v.5" },
      { key: "se", label: "Sensor health", to: "/sensors", icon: "M5 18a7 7 0 1 1 14 0M12 18l4-5" },
    ],
  },
  {
    label: "Work",
    roles: EVERYONE,
    links: [
      { key: "ca", label: "Cases", to: "/cases", icon: "M4 7h6l2 2h8v10H4z" },
      {
        key: "ap",
        label: "Action plan",
        to: "/actions",
        icon: "M5 5h14v15H5zM9 3v4M15 3v4M8 13l3 3 5-5",
      },
    ],
  },
  {
    label: "Performance",
    roles: READERS,
    links: [
      {
        key: "pf",
        label: "Performance",
        to: "/performance",
        icon: "M5 19V9M10 19V5M15 19v-7M20 19v-4",
      },
    ],
  },
  {
    label: "Models",
    roles: ["analyst", "model_engineer", "administrator"],
    links: [
      { key: "mo", label: "Models", to: "/models", icon: "M4 18l5-7 4 4 7-9" },
      {
        key: "ra",
        label: "Reviews and approvals",
        to: "/reviews",
        icon: "M6 4h12v16H6zM9 9l2 2 4-4M9 16h6",
      },
      {
        key: "fm",
        label: "Failure modes",
        to: "/library",
        icon: "M5 4h10l4 4v12H5zM9 12h6M9 16h4",
      },
    ],
  },
  {
    label: "Plant data",
    roles: ["model_engineer", "administrator"],
    links: [
      { key: "cf", label: "Setup checklist", to: "/setup", icon: "M5 12l4 4 10-10" },
      {
        key: "pe",
        label: "Plant and equipment",
        to: "/setup/plant",
        icon: "M12 3v5M12 8H6v5M12 8h6v5M4 13h4v6H4zM16 13h4v6h-4z",
      },
      {
        key: "at",
        label: "Equipment library",
        to: "/setup/types",
        icon: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM16.5 13v7M13 16.5h7",
      },
      {
        key: "tg",
        label: "Tags and mapping",
        to: "/setup/tags",
        icon: "M4 12l8-8h8v8l-8 8zM16 8v.5",
      },
      {
        key: "hd",
        label: "Historical data",
        to: "/setup/history",
        icon: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
      },
      { key: "ig", label: "Live data", to: "/system/ingestion", icon: "M4 12h4l3-7 4 14 3-7h2" },
    ],
  },
  {
    label: "Administration",
    roles: ["administrator"],
    links: [
      {
        key: "ad",
        label: "Administration",
        to: "/admin",
        icon: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM3 20a6 6 0 0 1 12 0M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14a6 6 0 0 1 3 6",
      },
    ],
  },
];

/** The page each role starts on, the widest role first for a user with several. */
const STARTS: readonly (readonly [role: string, path: string])[] = [
  ["administrator", "/fleet"],
  ["model_engineer", "/reviews"],
  ["analyst", "/fleet"],
  ["maintenance", "/actions"],
  ["manager", "/performance"],
  ["operator", "/units"],
];

export function startOf(user: User | null | undefined): string {
  const roles = user?.roles.map((r) => r.role) ?? [];
  return STARTS.find(([role]) => roles.includes(role))?.[1] ?? "/fleet";
}

/** The modules of the user's roles. */
export function menuFor(user: User | null | undefined): NavGroup[] {
  const roles = user?.roles.map((r) => r.role) ?? [];
  return NAV.filter((g) => g.roles.some((r) => roles.includes(r)));
}
