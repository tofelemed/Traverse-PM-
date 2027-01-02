import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  type AdminUser,
  type ApiKey,
  type IssuedKey,
  type KeyScope,
  ROLES,
  type RoleGrant,
  type UserFields,
  changeUser,
  createUser,
  fetchApiKeys,
  fetchUsers,
  issueApiKey,
  revokeApiKey,
  rotateApiKey,
} from "../../api/admin";
import { fetchAllAssets } from "../../api/assets";
import { errorMessages } from "../../api/client";
import { Dialog, HowTo, PageHeader, Panel, Pill, Problems } from "../../components/ui";
import {
  type KeySources,
  MIN_PASSWORD,
  MIN_USERNAME,
  emailProblems,
  passwordProblems,
  roleLabel,
  sourcesText,
} from "../admin/adminModel";
import { formatDateTime } from "../../app/format";
import { changesTo, heldIn, useSeen } from "../../app/seen";
import { useMe } from "../../app/session";
import { unread } from "../../components/unread";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { RowMenu } from "../../components/RowMenu";
import { ChangeSourcesDialog, SourcesField } from "./KeySources";

type Tab = "users" | "keys" | "roles";
const stamp = (iso: string | null) => (iso ? formatDateTime(new Date(iso)) : "Never");

const ROLE_RIGHTS: [string, string][] = [
  ["Viewer", "Read only"],
  ["Operator", "Acknowledges and shelves alerts, adds observations, requests model reviews"],
  ["Manager", "Read only, starts on Performance"],
  ["Reliability analyst", "As operator, plus cases, forecasts and sensor exclusions"],
  [
    "Maintenance planner",
    "Works on the cases assigned to them, records maintenance, plans outages",
  ],
  ["Model engineer", "As analyst, plus plant data, data-quality rules, models and failure modes"],
  ["Administrator", "Everything, including users, API keys, retention and the audit log"],
];

function useAssets() {
  return useQuery({ queryKey: ["assets", "all"], queryFn: ({ signal }) => fetchAllAssets(signal) });
}

function ScopeSelect({
  id,
  value,
  onChange,
}: {
  id: string;
  value: number | null;
  onChange: (v: number | null) => void;
}) {
  const assets = useAssets();
  const places = (assets.data ?? []).filter((a) => a.level !== "equipment");
  return (
    <select
      id={id}
      className="sl"
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
    >
      <option value="">All sites</option>
      {places.map((a) => (
        <option key={a.id} value={a.id}>
          {a.name} ({a.code})
        </option>
      ))}
    </select>
  );
}

function scopeText(grant: RoleGrant | undefined, names: Map<number, string>): string {
  if (!grant || grant.scope_asset_id === null) return "All sites";
  return names.get(grant.scope_asset_id) ?? `Equipment ${grant.scope_asset_id}`;
}

function AddUserDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const [username, setUsername] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [scope, setScope] = useState<number | null>(null);
  const [password, setPassword] = useState("");
  const [tried, setTried] = useState(false);
  const problems = [
    ...(name.trim() ? [] : ["Enter the person's name"]),
    ...(username.trim().length >= MIN_USERNAME
      ? []
      : [`Enter a user name of at least ${MIN_USERNAME} characters`]),
    ...emailProblems(email),
    ...passwordProblems(username, password),
  ];
  const save = useMutation({
    mutationFn: () =>
      createUser({
        username: username.trim(),
        display_name: name.trim(),
        email: email.trim() || null,
        password,
        roles: [{ role, scope_asset_id: scope }],
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["users"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Add user"
      onEdit={save.reset}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => {
              setTried(true);
              if (!problems.length) save.mutate();
            }}
          >
            Add user
          </button>
        </>
      }
    >
      <div className="fg">
        <div className="fld">
          <label htmlFor="au-n">Name</label>
          <input id="au-n" className="in" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="fld">
          <label htmlFor="au-u">User name</label>
          <input
            id="au-u"
            className="in"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="off"
          />
        </div>
        <div className="fld span2">
          <label htmlFor="au-e">E-mail (for notifications)</label>
          <input
            id="au-e"
            className="in"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
        <div className="fld">
          <label htmlFor="au-r">Role</label>
          <select id="au-r" className="sl" value={role} onChange={(e) => setRole(e.target.value)}>
            {ROLES.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="au-s">Scope</label>
          <ScopeSelect id="au-s" value={scope} onChange={setScope} />
        </div>
        <div className="fld span2">
          <label htmlFor="au-p">Temporary password (at least {MIN_PASSWORD} characters)</label>
          <input
            id="au-p"
            className="in"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
          />
        </div>
      </div>
      <p className="sec s13">The user chooses their own password at their first sign-in.</p>
      {tried && problems.length > 0 && <Problems messages={problems} />}
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

/** The name, e-mail address, role and scope of a user. */
function EditUserDialog({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const client = useQueryClient();
  const [name, setName] = useState(user.display_name);
  const [email, setEmail] = useState(user.email ?? "");
  const [role, setRole] = useState(user.roles[0]?.role ?? "viewer");
  const [scope, setScope] = useState<number | null>(user.roles[0]?.scope_asset_id ?? null);
  const [tried, setTried] = useState(false);
  const problems = emailProblems(email);
  const { seen, onError } = useSeen<UserFields>(user);
  // A user may hold more roles than this form shows: they are sent only when changed here.
  const sameRole = role === user.roles[0]?.role && scope === user.roles[0].scope_asset_id;
  const changes = changesTo<UserFields>(user, {
    display_name: name.trim(),
    email: email.trim() || null,
    roles: sameRole ? user.roles : [{ role, scope_asset_id: scope }],
  });
  const save = useMutation({
    mutationFn: () =>
      changeUser(user.id, {
        ...changes,
        ...("email" in changes ? { email: email.trim() } : {}), // blank: no address
        seen: heldIn(seen, changes),
      }),
    onError,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["users"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Edit ${user.display_name}`}
      onEdit={save.reset}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending || !name.trim()}
            onClick={() => {
              setTried(true);
              if (!problems.length) save.mutate();
            }}
          >
            Save
          </button>
        </>
      }
    >
      <div className="fg">
        <div className="fld">
          <label htmlFor="ur-n">Name</label>
          <input id="ur-n" className="in" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="fld">
          <label htmlFor="ur-e">E-mail (for notifications)</label>
          <input
            id="ur-e"
            className="in"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
        <div className="fld">
          <label htmlFor="ur-r">Role</label>
          <select id="ur-r" className="sl" value={role} onChange={(e) => setRole(e.target.value)}>
            {ROLES.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="ur-s">Scope</label>
          <ScopeSelect id="ur-s" value={scope} onChange={setScope} />
        </div>
      </div>
      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

function PasswordDialog({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const problems = passwordProblems(user.username, password);
  const save = useMutation({
    mutationFn: () => changeUser(user.id, { password }),
    onSuccess: onClose,
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Reset password for ${user.display_name}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={problems.length > 0 || save.isPending}
            onClick={() => save.mutate()}
          >
            Reset password
          </button>
        </>
      }
    >
      <div className="fld">
        <label htmlFor="pw-n">New temporary password</label>
        <input
          id="pw-n"
          className="in"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
        />
      </div>
      <p className="sec s13">
        Unlocks the account and signs the user out everywhere. They choose a new password at the
        next sign-in.
      </p>
      {password && problems.length > 0 && <Problems messages={problems} />}
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

function IssueKeyDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [scope, setScope] = useState<KeyScope>("ingest");
  const [sources, setSources] = useState<KeySources>(null);
  const [issued, setIssued] = useState<IssuedKey | null>(null);
  const [copied, setCopied] = useState(false);
  const save = useMutation({
    mutationFn: () =>
      issueApiKey({ name: name.trim(), scope, sources: scope === "ingest" ? sources : null }),
    onSuccess: (key) => {
      setIssued(key);
      void client.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });
  if (issued)
    return (
      <Dialog
        open
        onOpenChange={(o) => !o && onClose()}
        keepsTyping={false}
        title="Key shown once"
        footer={
          <button className="btn btn-p" type="button" onClick={onClose}>
            Done
          </button>
        }
      >
        <p className="s13">Copy the key now. It is not shown again.</p>
        <div style={{ display: "flex", gap: 8 }}>
          <input
            className="in mono"
            readOnly
            value={issued.key}
            aria-label="API key"
            onFocus={(e) => e.target.select()}
          />
          <button
            className="btn btn-s"
            type="button"
            onClick={() =>
              void navigator.clipboard.writeText(issued.key).then(() => setCopied(true))
            }
          >
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
      </Dialog>
    );
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Issue an API key"
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={
              !name.trim() || (scope === "ingest" && sources?.length === 0) || save.isPending
            }
            onClick={() => save.mutate()}
          >
            Issue key
          </button>
        </>
      }
    >
      <div className="fg">
        <div className="fld span2">
          <label htmlFor="ik-n">Name</label>
          <input
            id="ik-n"
            className="in"
            placeholder="For example Gateway site A"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="fld span2">
          <label htmlFor="ik-s">Scope</label>
          <select
            id="ik-s"
            className="sl"
            value={scope}
            onChange={(e) => setScope(e.target.value as KeyScope)}
          >
            <option value="ingest">Send data: samples and history (gateways)</option>
            <option value="results-read">Read results: health results for plant systems</option>
          </select>
        </div>
        {scope === "ingest" && <SourcesField value={sources} onChange={setSources} />}
      </div>
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}

function KeysTable() {
  const client = useQueryClient();
  const keys = useQuery({ queryKey: ["api-keys"], queryFn: ({ signal }) => fetchApiKeys(signal) });
  const [rotated, setRotated] = useState<IssuedKey | null>(null);
  const [revoking, setRevoking] = useState<ApiKey | null>(null);
  const [limiting, setLimiting] = useState<ApiKey | null>(null);
  const rotate = useMutation({
    mutationFn: (k: ApiKey) => rotateApiKey(k.id),
    onSuccess: (k) => {
      setRotated(k);
      void client.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (k: ApiKey) => revokeApiKey(k.id),
    onSuccess: () => {
      setRevoking(null);
      void client.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });
  const waiting = unread([keys]);
  if (waiting) return waiting;
  return (
    <>
      <div className="tw">
        <table className="tb">
          <caption className="sr">API keys</caption>
          <thead>
            <tr>
              <th>Name</th>
              <th>Key</th>
              <th>Scope</th>
              <th>Sources</th>
              <th>Issued</th>
              <th>Last used</th>
              <th>Status</th>
              <th aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {(keys.data ?? []).map((k) => (
              <tr key={k.id}>
                <td>
                  <b>{k.name}</b>
                </td>
                <td className="sec">{k.prefix}…</td>
                <td>{k.scope === "ingest" ? "Send data" : "Read results"}</td>
                <td>{k.scope === "ingest" ? sourcesText(k.sources) : "—"}</td>
                <td>{stamp(k.created_at)}</td>
                <td>{stamp(k.last_used_at)}</td>
                <td>
                  {k.revoked_at ? (
                    <Pill tone="unknown">Revoked</Pill>
                  ) : (
                    <Pill tone="info">Active</Pill>
                  )}
                </td>
                <td className="r">
                  {!k.revoked_at && (
                    <RowMenu
                      of={k.name}
                      actions={[
                        { label: "Rotate", onSelect: () => rotate.mutate(k) },
                        ...(k.scope === "ingest"
                          ? [{ label: "Change sources", onSelect: () => setLimiting(k) }]
                          : []),
                        { label: "Revoke", danger: true, onSelect: () => setRevoking(k) },
                      ]}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Problems messages={rotate.isError ? errorMessages(rotate.error) : []} />
      {rotated && (
        <Dialog
          open
          onOpenChange={(o) => !o && setRotated(null)}
          title="Key shown once"
          footer={
            <button className="btn btn-p" type="button" onClick={() => setRotated(null)}>
              Done
            </button>
          }
        >
          <p className="s13">
            Copy the new key now; it is not shown again. The old key works until you revoke it, so
            switch the sending system first.
          </p>
          <input
            className="in mono"
            readOnly
            value={rotated.key}
            aria-label="API key"
            onFocus={(e) => e.target.select()}
          />
        </Dialog>
      )}
      {limiting && <ChangeSourcesDialog of={limiting} onClose={() => setLimiting(null)} />}
      {revoking && (
        <Dialog
          open
          onOpenChange={(o) => !o && setRevoking(null)}
          title={`Revoke ${revoking.name}?`}
          footer={
            <>
              <button className="btn btn-s" type="button" onClick={() => setRevoking(null)}>
                Keep it
              </button>
              <button
                className="btn btn-d"
                type="button"
                disabled={revoke.isPending}
                onClick={() => revoke.mutate(revoking)}
              >
                Revoke
              </button>
            </>
          }
        >
          <p className="s13">
            Key {revoking.prefix}…, issued {stamp(revoking.created_at)}, last used{" "}
            {stamp(revoking.last_used_at).replace("Never", "never")}. Anything using it is refused
            from now on, and this cannot be undone.
          </p>
          <Problems messages={revoke.isError ? errorMessages(revoke.error) : []} />
        </Dialog>
      )}
    </>
  );
}

/** The tabs Users, API keys and Roles of Administration. */
export function UsersPage({ tab }: { tab: Tab }) {
  const client = useQueryClient();
  const users = useQuery({ queryKey: ["users"], queryFn: ({ signal }) => fetchUsers(signal) });
  const assets = useAssets();
  const [adding, setAdding] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [editing, setEditing] = useState<AdminUser | null>(null);
  const [leaving, setLeaving] = useState<AdminUser | null>(null);
  const [passwordOf, setPasswordOf] = useState<AdminUser | null>(null);
  const toggle = useMutation({
    mutationFn: (u: AdminUser) => changeUser(u.id, { active: !u.active }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["users"] }),
  });
  const me = useMe();
  const names = new Map((assets.data ?? []).map((a) => [a.id, a.name]));
  const [now] = useState(() => Date.now());
  return (
    <>
      <PageHeader
        title="Users and roles"
        actions={
          <>
            <HowTo title="Users and roles">
              One role for each person, optionally limited to a site, area or unit. Five failed
              sign-ins lock an account for 15 minutes.
            </HowTo>
            {tab === "keys" ? (
              <button className="btn btn-p" type="button" onClick={() => setIssuing(true)}>
                Issue a key
              </button>
            ) : (
              tab === "users" && (
                <button className="btn btn-p" type="button" onClick={() => setAdding(true)}>
                  Add user
                </button>
              )
            )}
          </>
        }
      />
      <Panel>
        {tab === "users" &&
          (!users.data ? (
            unread([users])
          ) : (
            <div className="tw">
              <table className="tb">
                <thead>
                  <tr>
                    <th>User</th>
                    <th>E-mail</th>
                    <th>Role</th>
                    <th>Scope</th>
                    <th>Status</th>
                    <th>Last sign-in</th>
                    <th aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {(users.data ?? []).map((u) => {
                    const locked = u.locked_until && Date.parse(u.locked_until) > now;
                    return (
                      <tr key={u.id}>
                        <td>
                          <b>{u.display_name}</b>
                        </td>
                        <td>{u.email ?? u.username}</td>
                        <td>{u.roles.map((r) => roleLabel(r.role)).join(", ")}</td>
                        <td>{scopeText(u.roles[0], names)}</td>
                        <td>
                          {!u.active ? (
                            <Pill tone="unknown">Inactive</Pill>
                          ) : locked ? (
                            <Pill tone="warning">Locked, failed sign-ins</Pill>
                          ) : (
                            <Pill tone="info">Active</Pill>
                          )}
                        </td>
                        <td>{stamp(u.last_login_at)}</td>
                        <td className="r">
                          <RowMenu
                            of={u.display_name}
                            actions={[
                              { label: "Edit", onSelect: () => setEditing(u) },
                              { label: "Reset password", onSelect: () => setPasswordOf(u) },
                              u.id !== me.data?.id && {
                                label: u.active ? "Deactivate" : "Activate",
                                danger: u.active,
                                onSelect: () => (u.active ? setLeaving(u) : toggle.mutate(u)),
                              },
                            ]}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <Problems messages={toggle.isError ? errorMessages(toggle.error) : []} />
            </div>
          ))}
        {tab === "keys" && <KeysTable />}
        {tab === "roles" && (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Role</th>
                  <th>What it may do</th>
                </tr>
              </thead>
              <tbody>
                {ROLE_RIGHTS.map(([role, rights]) => (
                  <tr key={role}>
                    <td>
                      <b>{role}</b>
                    </td>
                    <td className="wn">{rights}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {adding && <AddUserDialog onClose={() => setAdding(false)} />}
      {issuing && <IssueKeyDialog onClose={() => setIssuing(false)} />}
      {editing && <EditUserDialog user={editing} onClose={() => setEditing(null)} />}
      {leaving && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setLeaving(null)}
          title={`Deactivate ${leaving.display_name}?`}
          consequence="They are signed out at once and can no longer sign in."
          confirmLabel="Deactivate"
          onConfirm={async () => {
            await toggle.mutateAsync(leaving);
          }}
        />
      )}
      {passwordOf && <PasswordDialog user={passwordOf} onClose={() => setPasswordOf(null)} />}
    </>
  );
}
