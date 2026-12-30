import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { ChooseOwnPassword } from "../pages/account/ChangePassword";
import { useMe, usePlantTimeZone } from "./session";

/** Screens need a session; without one, go to sign-in and come back afterwards. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const me = useMe();
  const signedIn = !!me.data && !me.data.must_change_password;
  const zone = usePlantTimeZone(signedIn);
  const location = useLocation();
  // Wait for the first answer only: a refetch never takes the screens away.
  if (me.isPending || (signedIn && !zone.isFetched)) {
    return (
      <p role="status" className="muted" style={{ padding: 24 }}>
        Loading…
      </p>
    );
  }
  if (me.isError) {
    return (
      <p role="alert" style={{ padding: 24 }}>
        {me.error.message}
      </p>
    );
  }
  if (!me.data) {
    const next = location.pathname + location.search;
    return <Navigate to={`/sign-in?next=${encodeURIComponent(next)}`} replace />;
  }
  if (me.data.must_change_password) return <ChooseOwnPassword username={me.data.username} />;
  return <>{children}</>;
}
