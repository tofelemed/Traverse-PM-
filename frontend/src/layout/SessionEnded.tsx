import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useId, useState, useSyncExternalStore } from "react";

import { signIn } from "../api/auth";
import { ApiError, sessionEnded } from "../api/client";
import { ME_KEY } from "../app/queryClient";
import { useMe } from "../app/session";
import { Dialog, Problems } from "../components/ui";

/**
 * Asks for the password when a change is refused because the session has ended. The page
 * behind it stays, so nothing typed is lost: after signing in the user saves again.
 */
export function SessionEnded() {
  const ended = useSyncExternalStore(sessionEnded.subscribe, sessionEnded.get);
  return ended ? <SignInAgain /> : null;
}

function SignInAgain() {
  const client = useQueryClient();
  const me = useMe().data;
  const id = useId();
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation(); // the dialog may have been opened from inside another form
    if (!password || !me) return;
    setBusy(true);
    setError(null);
    try {
      const user = await signIn(me.username, password);
      client.setQueryData(ME_KEY, user);
      sessionEnded.set(false);
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== ME_KEY[0] });
    } catch (caught) {
      setBusy(false);
      setPassword("");
      setError(
        caught instanceof ApiError && caught.status !== 401
          ? caught.message
          : "Sign-in failed. Check your password.",
      );
    }
  };
  const leave = () => {
    sessionEnded.set(false);
    client.setQueryData(ME_KEY, null); // the route guard opens the sign-in page
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && leave()}
      title="Your session has ended"
      keepsTyping={false}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={leave}>
            Sign in as another user
          </button>
          <button className="btn btn-p" type="submit" form={id} disabled={busy || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </>
      }
    >
      <form id={id} onSubmit={(e) => void submit(e)}>
        <p className="s13">Sign in again, then save. What you entered is kept.</p>
        <div className="fld">
          <label htmlFor={`${id}-p`}>Password of {me?.username}</label>
          <input
            id={`${id}-p`}
            className="in"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        <Problems messages={error ? [error] : []} />
      </form>
    </Dialog>
  );
}
