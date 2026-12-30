import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { changePassword } from "../../api/auth";
import { errorMessages } from "../../api/client";
import { ME_KEY } from "../../app/queryClient";
import { useMe, useSignOut } from "../../app/session";
import { Dialog, Problems } from "../../components/ui";
import { passwordProblems } from "../admin/adminModel";

/** The current password, a new one twice; problems shown once the user has tried. */
function usePasswordForm(username: string, onDone: () => void) {
  const client = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [tried, setTried] = useState(false);
  const problems = [
    ...(current ? [] : ["Give your current password"]),
    ...passwordProblems(username, next),
    ...(next && next === current ? ["Choose a password different from the current one"] : []),
    ...(again === next ? [] : ["The new password and its repeat differ"]),
  ];
  const save = useMutation({
    mutationFn: () => changePassword(current, next),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ME_KEY });
      onDone();
    },
  });
  const submit = () => {
    setTried(true);
    if (!problems.length) save.mutate();
  };
  const fields = (
    <>
      <div className="fld">
        <label htmlFor="cp-c">Current password</label>
        <input
          id="cp-c"
          className="in"
          type="password"
          value={current}
          autoComplete="current-password"
          onChange={(e) => setCurrent(e.target.value)}
        />
      </div>
      <div className="fld">
        <label htmlFor="cp-n">New password</label>
        <input
          id="cp-n"
          className="in"
          type="password"
          value={next}
          autoComplete="new-password"
          onChange={(e) => setNext(e.target.value)}
        />
      </div>
      <div className="fld">
        <label htmlFor="cp-a">New password, again</label>
        <input
          id="cp-a"
          className="in"
          type="password"
          value={again}
          autoComplete="new-password"
          onChange={(e) => setAgain(e.target.value)}
        />
      </div>
      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </>
  );
  return { fields, submit, busy: save.isPending };
}

/** Change your own password from the account menu. */
export function ChangePasswordDialog({ onClose }: { onClose: () => void }) {
  const me = useMe();
  const form = usePasswordForm(me.data?.username ?? "", onClose);
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Change your password"
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-p" type="button" disabled={form.busy} onClick={form.submit}>
            Change password
          </button>
        </>
      }
    >
      {form.fields}
      <p className="sec s13">Your other sessions end; this one stays signed in.</p>
    </Dialog>
  );
}

/**
 * Shown instead of every screen while the password is one an administrator set: the user
 * chooses their own first (ASVS 2.3.1).
 */
export function ChooseOwnPassword({ username }: { username: string }) {
  const signOut = useSignOut();
  const form = usePasswordForm(username, () => {});
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    form.submit();
  };
  return (
    <div className="app">
      <div className="login">
        <div className="form">
          <form className="box" onSubmit={submit} noValidate aria-label="Choose your password">
            <h1 className="cap2" style={{ margin: 0 }}>
              Choose your password
            </h1>
            <p className="sec s13">
              Your password was set by an administrator. Choose your own before you continue.
            </p>
            {form.fields}
            <button className="btn btn-p" type="submit" disabled={form.busy}>
              Save and continue
            </button>
            <button className="btn btn-s" type="button" onClick={() => void signOut()}>
              Sign out
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
