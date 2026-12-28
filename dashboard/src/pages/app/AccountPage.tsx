import React, { useEffect, useState } from "react";
import { UserCog } from "lucide-react";
import { api } from "../../api/http";
import { RoleBadge, Section, SEVERITIES, useMutation } from "../../components/settings";
import { PixelLoader } from "../../components/PixelLoader";
import { ConfirmButton, DataState, ErrorAlert, Field, PageHeader } from "../../components/ui";
import { useAuth } from "../../context/AuthContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime, formatRelative } from "../../lib/format";
import type { Severity, User } from "../../types";

interface Session {
  id: string;
  ip: string | null;
  user_agent: string | null;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  current: boolean;
}

function Saved({ text }: { text: string | null }) {
  return text ? (
    <span className="small muted" role="status">
      {text}
    </span>
  ) : null;
}

function ProfileSection({ user }: { user: User }) {
  const { refresh } = useAuth();
  const { mutate, pending, error } = useMutation();
  const [fullName, setFullName] = useState(user.full_name);
  const [minSeverity, setMinSeverity] = useState<Severity>(SEVERITIES.find((s) => s === user.preferences.in_app_min_severity) ?? "low");
  const [saved, setSaved] = useState<string | null>(null);
  const [resent, setResent] = useState(false);
  useEffect(() => setFullName(user.full_name), [user.full_name]);

  const save = async (body: Record<string, unknown>, message: string) => {
    setSaved(null);
    const ok = await mutate(async () => {
      await api.patch("/auth/me", body);
      await refresh();
    });
    if (ok) setSaved(message);
  };
  const resend = async () => setResent(await mutate(() => api.post("/auth/resend-verification")));

  return (
    <>
      <Section title="Profile">
        <form
          className="glass-card stack"
          onSubmit={(e) => {
            e.preventDefault();
            void save({ full_name: fullName.trim() }, "Name saved.");
          }}
        >
          {error && <ErrorAlert message={error} />}
          <div className="form-grid">
            <Field label="Full name">
              <input value={fullName} onChange={(e) => setFullName(e.target.value)} required maxLength={128} autoComplete="name" />
            </Field>
            <Field label="Email address" hint="Your email address is your sign-in name and cannot be changed here.">
              <input value={user.email} readOnly />
            </Field>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={pending || !fullName.trim() || fullName.trim() === user.full_name}>
              Save name
            </button>
            {user.email_verified ? (
              <span className="badge status-resolved">Email verified</span>
            ) : (
              <>
                <span className="badge sev-medium">Email not verified</span>
                <button type="button" className="btn btn-secondary" disabled={pending || resent} onClick={() => void resend()}>
                  Resend verification email
                </button>
              </>
            )}
            <Saved text={resent ? `Verification email requested for ${user.email}. It arrives only if email delivery is configured on this deployment.` : saved} />
          </div>
        </form>
      </Section>

      <Section title="Notification preferences">
        <div className="glass-card stack">
          <div className="form-grid">
            <Field label="In-app notifications from severity" hint="Incidents below this severity do not appear in your notification bell.">
              <select value={minSeverity} disabled={pending} onChange={(e) => {
                const next = e.target.value as Severity;
                setMinSeverity(next);
                void save({ preferences: { in_app_min_severity: next } }, "Preference saved.");
              }}>
                {SEVERITIES.map((s) => (
                  <option key={s} value={s}>
                    {s} and above
                  </option>
                ))}
              </select>
            </Field>
          </div>
        </div>
      </Section>
    </>
  );
}

function PasswordSection({ onChanged }: { onChanged: () => void }) {
  const { mutate, pending, error } = useMutation(onChanged);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [done, setDone] = useState(false);
  const mismatch = confirm.length > 0 && next !== confirm;
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setDone(false);
    if (next !== confirm) return;
    const ok = await mutate(() => api.post("/auth/change-password", { current_password: current, new_password: next }));
    if (ok) {
      setCurrent("");
      setNext("");
      setConfirm("");
      setDone(true);
    }
  };
  return (
    <Section title="Change password">
      <form className="glass-card stack" onSubmit={submit}>
        {error && <ErrorAlert message={error} />}
        <div className="form-grid">
          <Field label="Current password">
            <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} required autoComplete="current-password" />
          </Field>
          <Field label="New password">
            <input type="password" value={next} onChange={(e) => setNext(e.target.value)} required maxLength={256} autoComplete="new-password" />
          </Field>
          <Field label="Confirm new password" hint={mismatch ? "The two new passwords do not match." : undefined}>
            <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required maxLength={256} autoComplete="new-password" aria-invalid={mismatch} />
          </Field>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={pending || !current || !next || next !== confirm}>
            Change password
          </button>
          <Saved text={done ? "Password changed. Your other sessions were signed out." : null} />
        </div>
      </form>
    </Section>
  );
}

export default function AccountPage() {
  const { user, memberships } = useAuth();
  const sessions = useApi<Session[]>(user ? "/auth/sessions" : null);
  const { mutate, pending, error: actionError } = useMutation(sessions.reload);

  if (!user) return <PixelLoader label="LOADING ACCOUNT..." />;
  const others = (sessions.data ?? []).filter((s) => !s.current).length;

  return (
    <div className="stack-lg">
      <PageHeader kicker="YOUR ACCOUNT" title="Account" description="Your profile, password, notification preferences and signed-in devices." icon={<UserCog size={14} aria-hidden="true" />} />

      <ProfileSection key={user.id} user={user} />
      <PasswordSection onChanged={sessions.reload} />

      <Section
        title="Active sessions"
        actions={
          others > 0 ? (
            <ConfirmButton
              label="Sign out everywhere else"
              confirmLabel="Sign out other sessions"
              message={`Sign out ${others} other ${others === 1 ? "session" : "sessions"}? This device stays signed in.`}
              onConfirm={async () => void (await mutate(() => api.post("/auth/sessions/revoke-others")))}
            />
          ) : undefined
        }
      >
        {actionError && <ErrorAlert message={actionError} />}
        <DataState loading={sessions.loading} error={sessions.error} onRetry={sessions.reload} loadingLabel="LOADING SESSIONS...">
          <div className="glass-card table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Device</th>
                  <th>IP address</th>
                  <th>Signed in</th>
                  <th>Last active</th>
                  <th>Expires</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {(sessions.data ?? []).map((s) => (
                  <tr key={s.id}>
                    <td className="small">
                      <div className="cell-truncate" title={s.user_agent ?? undefined}>
                        {s.user_agent ?? "Unknown client"}
                      </div>
                      {s.current && <span className="badge badge-accent">This device</span>}
                    </td>
                    <td className="mono small">{s.ip ?? "—"}</td>
                    <td className="mono small">{formatDateTime(s.created_at)}</td>
                    <td className="mono small">{formatRelative(s.last_seen_at)}</td>
                    <td className="mono small">{formatDateTime(s.expires_at)}</td>
                    <td>
                      {s.current ? (
                        <span className="muted small">Use sign out in the sidebar</span>
                      ) : (
                        <ConfirmButton
                          label="Revoke"
                          confirmLabel="Revoke session"
                          message="Sign this session out? Whoever is using it must sign in again."
                          disabled={pending}
                          onConfirm={async () => void (await mutate(() => api.delete(`/auth/sessions/${s.id}`)))}
                        />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </DataState>
      </Section>

      <Section title="Organizations">
        {memberships.length === 0 ? (
          <div className="glass-card muted small">You are not a member of any organization. Ask an organization admin to send an invitation to {user.email}.</div>
        ) : (
          <div className="glass-card table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Organization</th>
                  <th>Slug</th>
                  <th>Your role</th>
                </tr>
              </thead>
              <tbody>
                {memberships.map((m) => (
                  <tr key={m.org_id}>
                    <td>{m.org_name}</td>
                    <td className="mono small">{m.org_slug}</td>
                    <td>
                      <RoleBadge role={m.role} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
    </div>
  );
}
