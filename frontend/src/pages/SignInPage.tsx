import { type FormEvent, useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router-dom";

import { ApiError } from "../api/client";
import { safeNext } from "../app/navigation";
import { useMe, useSignIn } from "../app/session";
import { type Theme, applyTheme, storedTheme } from "../app/theme";
import { Icon } from "../components/icon";
import { ICONS } from "../components/icons";
import { SignInCover } from "./SignInCover";

export function SignInPage() {
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const me = useMe();
  const signIn = useSignIn();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [shown, setShown] = useState(false);
  const [caps, setCaps] = useState(false);
  const [tried, setTried] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [theme, setTheme] = useState<Theme>(storedTheme);

  if (me.data) return <Navigate to={next} replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setTried(true);
    if (!username.trim() || !password) return;
    setBusy(true);
    setError(null);
    try {
      await signIn(username.trim(), password);
      void navigate(next, { replace: true });
    } catch (caught) {
      setPassword("");
      setError(
        caught instanceof ApiError && caught.status !== 401
          ? caught.message
          : "Sign-in failed. Check your user name and password, or contact your administrator.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="app">
      <div className="login">
        <SignInCover />
        <div className="form">
          <form className="box" onSubmit={submit} noValidate aria-label="Sign in">
            <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
              <b style={{ fontSize: 24 }}>Traverse</b>
              <span
                style={{ fontSize: 20, fontWeight: 600, color: "var(--traverse-action-primary)" }}
              >
                PM
              </span>
            </div>
            <div className="notice">For authorized users only. Sign-in attempts are recorded.</div>
            <div className="fld">
              <label htmlFor="lg-u">User name or e-mail</label>
              <input
                id="lg-u"
                className="in"
                name="username"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
              {tried && !username.trim() && (
                <span className="err">Enter your user name or e-mail.</span>
              )}
            </div>
            <div className="fld">
              <label htmlFor="lg-p">Password</label>
              <div className="reveal">
                <input
                  id="lg-p"
                  className="in"
                  name="password"
                  type={shown ? "text" : "password"}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  onKeyUp={(e) => setCaps(e.getModifierState("CapsLock"))}
                />
                <button
                  type="button"
                  aria-label="Show password"
                  aria-pressed={shown}
                  title={shown ? "Hide password" : "Show password"}
                  onClick={() => setShown(!shown)}
                >
                  <Icon d={shown ? ICONS.eyeOff : ICONS.eye} size={20} />
                </button>
              </div>
              {caps && (
                <span className="err" style={{ color: "var(--traverse-status-warning-fg)" }}>
                  Caps Lock is on.
                </span>
              )}
              {tried && !password && <span className="err">Enter your password.</span>}
            </div>
            {error && (
              <div className="notice bad" role="alert">
                {error}
              </div>
            )}
            <button
              className="btn btn-p"
              type="submit"
              disabled={busy}
              style={{ height: 44, width: "100%" }}
            >
              {busy ? "Signing in…" : "Sign in"}
            </button>
            <p className="sec s13">Forgotten password? Contact your site administrator.</p>
            {!navigator.onLine && (
              <span className="pill p-warning">
                <span className="d" />
                Browser offline
              </span>
            )}
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button
                className="btn btn-g btn-sm"
                type="button"
                onClick={() => {
                  const nextTheme: Theme = theme === "day" ? "night" : "day";
                  applyTheme(nextTheme);
                  setTheme(nextTheme);
                }}
              >
                {theme === "day" ? "Switch to night mode" : "Switch to day mode"}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
