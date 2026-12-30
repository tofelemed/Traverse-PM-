import type { User } from "../../api/auth";
import type { NotificationEvent } from "../../api/notifications";

/** The events a user can usefully choose: the model review is for model engineers, the
 * stale-source warning for administrators (UCS §6.10). */
export function eventsFor(
  events: NotificationEvent[],
  user: User | null | undefined,
): NotificationEvent[] {
  const roles = new Set(user?.roles.map((r) => r.role) ?? []);
  return events.filter(
    (e) =>
      (e.value !== "model_review" || roles.has("model_engineer") || roles.has("administrator")) &&
      (e.value !== "source_stale" || roles.has("administrator")),
  );
}
