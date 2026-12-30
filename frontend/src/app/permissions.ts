/**
 * What the signed-in user may do, as the server states it (ARC §9.2). Screens use it to leave
 * out actions that the server would refuse; the server still decides on every request.
 */
import type { Permission, User } from "../api/auth";
import { useMe } from "./session";

/** `assigned`: the case at hand is assigned to the user, so an "assigned" grant counts. */
export function can(
  user: User | null | undefined,
  permission: Permission,
  assigned = false,
): boolean {
  const grant = user?.permissions?.[permission];
  return grant === "yes" || (assigned && grant === "assigned");
}

export function useCan(): (permission: Permission, assigned?: boolean) => boolean {
  const user = useMe().data;
  return (permission, assigned) => can(user, permission, assigned);
}
