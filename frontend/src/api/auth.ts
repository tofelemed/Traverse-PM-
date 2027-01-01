import { ApiError, api, setCsrfToken } from "./client";

export interface Role {
  role: string;
  scope_asset_id: number | null;
}

/** The permissions of ARC §9.2, as the server names them. */
export type Permission =
  | "view"
  | "observe"
  | "alert_actions"
  | "record_maintenance"
  | "plan_outage"
  | "run_forecasts"
  | "manage_cases"
  | "work_on_cases"
  | "sensor_exclusion"
  | "registry"
  | "data_quality_rules"
  | "models"
  | "failure_modes"
  | "administration"
  | "audit_log"
  | "own_subscriptions";

/** "assigned": only on cases assigned to the user. */
export type Grant = "yes" | "assigned";

export interface User {
  id: number;
  username: string;
  display_name: string;
  email: string | null;
  roles: Role[];
  /** What the roles allow somewhere in the plant; a permission not named is not granted. */
  permissions: Partial<Record<Permission, Grant>>;
  /** The password was set by an administrator: the user changes it before anything else. */
  must_change_password?: boolean;
  /** The release of PMP that answered. */
  app_version?: string;
  /** Which installation this is, such as Pre-production; empty for production. */
  environment?: string;
}

interface SessionOut {
  user: User;
  csrf_token: string;
  version?: string;
  environment?: string;
}

/** The signed-in user, or null when there is no session. */
export async function fetchMe(signal?: AbortSignal): Promise<User | null> {
  try {
    const session = await api<SessionOut>("/auth/me", { signal });
    setCsrfToken(session.csrf_token);
    return { ...session.user, app_version: session.version, environment: session.environment };
  } catch (error) {
    if (error instanceof ApiError && error.unauthenticated) {
      setCsrfToken(null);
      return null;
    }
    throw error;
  }
}

export async function signIn(username: string, password: string): Promise<User> {
  const session = await api<SessionOut>("/auth/login", {
    method: "POST",
    body: { username, password },
  });
  setCsrfToken(session.csrf_token);
  return { ...session.user, app_version: session.version, environment: session.environment };
}

export async function signOut(): Promise<void> {
  try {
    await api<void>("/auth/logout", { method: "POST" });
  } finally {
    setCsrfToken(null);
  }
}

export function changePassword(current: string, next: string): Promise<void> {
  return api<void>("/auth/password", {
    method: "POST",
    body: { current_password: current, new_password: next },
  });
}
