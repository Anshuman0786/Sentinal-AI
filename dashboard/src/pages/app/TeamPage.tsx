import React, { useState } from "react";
import { UserPlus, Users } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/http";
import { NoOrganization, RoleBadge, ROLES, SecretModal, Section, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, Field, PageHeader } from "../../components/ui";
import { useAuth } from "../../context/AuthContext";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime } from "../../lib/format";
import type { Role } from "../../types";

interface Member {
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  joined_at: string;
}
interface Invitation {
  id: string;
  email: string;
  role: Role;
  expires_at: string;
  created_at: string;
  /** Present only in the create response. */
  accept_url: string | null;
}
interface UsageSummary {
  plan: { name: string; max_members: number | null };
  current: { members: number };
}

export default function TeamPage() {
  const { org, orgPath, can } = useWorkspace();
  const { user, refresh } = useAuth();
  const navigate = useNavigate();
  const isAdmin = can("admin");
  const isOwner = org?.role === "owner";
  const members = useApi<Member[]>(orgPath ? `${orgPath}/members` : null);
  const usage = useApi<UsageSummary>(orgPath ? `${orgPath}/usage` : null);
  const invitations = useApi<Invitation[]>(orgPath && isAdmin ? `${orgPath}/invitations` : null);
  const reloadAll = () => {
    members.reload();
    usage.reload();
    invitations.reload();
  };
  const { mutate, pending, error: actionError } = useMutation(reloadAll);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("developer");
  const [created, setCreated] = useState<Invitation | null>(null);

  if (!orgPath || !org) return <NoOrganization />;

  const changeRole = (member: Member, next: Role) =>
    mutate(async () => {
      await api.patch(`${orgPath}/members/${member.user_id}`, { role: next });
      if (member.user_id === user?.id) await refresh();
    });
  const remove = (member: Member) =>
    mutate(async () => {
      await api.delete(`${orgPath}/members/${member.user_id}`);
      if (member.user_id === user?.id) {
        await refresh();
        navigate("/app");
      }
    });
  const invite = (event: React.FormEvent) => {
    event.preventDefault();
    void mutate(async () => {
      setCreated(await api.post<Invitation>(`${orgPath}/invitations`, { email: email.trim(), role }));
      setEmail("");
    });
  };
  // Only owners may grant or change ownership; the API enforces the remaining rules.
  const roleOptions = ROLES.filter((r) => r !== "owner" || isOwner);
  const limit = usage.data?.plan.max_members;

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org.org_name} / ACCESS`.toUpperCase()}
        title="Team"
        description="People who can sign in to this organization and what each of them is allowed to do."
        icon={<Users size={14} aria-hidden="true" />}
      />

      {usage.data && (
        <div className="notice" role="status">
          {usage.data.current.members} {usage.data.current.members === 1 ? "member" : "members"}
          {limit === null || limit === undefined ? ` — the ${usage.data.plan.name} plan has no member limit.` : ` of ${limit} allowed by the ${usage.data.plan.name} plan. Pending invitations count towards the limit.`}
        </div>
      )}
      {actionError && <ErrorAlert message={actionError} />}

      <Section title="Members">
        <DataState loading={members.loading} error={members.error} onRetry={members.reload} loadingLabel="LOADING MEMBERS...">
          <div className="glass-card table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Email</th>
                  <th>Role</th>
                  <th>Joined</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {(members.data ?? []).map((m) => {
                  const self = m.user_id === user?.id;
                  const manageable = isAdmin && (m.role !== "owner" || isOwner);
                  return (
                    <tr key={m.user_id}>
                      <td>
                        {m.full_name} {self && <span className="badge badge-neutral">You</span>}
                      </td>
                      <td className="mono small">{m.email}</td>
                      <td>
                        {manageable ? (
                          <select value={m.role} disabled={pending} aria-label={`Role of ${m.full_name}`} onChange={(e) => void changeRole(m, e.target.value as Role)}>
                            {roleOptions.map((r) => (
                              <option key={r} value={r}>
                                {r}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <RoleBadge role={m.role} />
                        )}
                      </td>
                      <td className="mono small">{formatDateTime(m.joined_at)}</td>
                      <td>
                        {self ? (
                          <ConfirmButton
                            label="Leave"
                            confirmLabel="Leave organization"
                            message={`Leave ${org.org_name}? You lose access immediately and need a new invitation to return.`}
                            onConfirm={async () => void (await remove(m))}
                          />
                        ) : manageable ? (
                          <ConfirmButton
                            label="Remove"
                            confirmLabel="Remove member"
                            message={`Remove ${m.full_name} (${m.email}) from ${org.org_name}? They lose access immediately.`}
                            onConfirm={async () => void (await remove(m))}
                          />
                        ) : (
                          <span className="muted small">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </DataState>
      </Section>

      {isAdmin ? (
        <Section title="Invitations">
          <form className="glass-card stack" onSubmit={invite} aria-label="Invite a member">
            <div className="form-grid">
              <Field label="Email address">
                <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
              </Field>
              <Field label="Role" hint="Viewer: read only. Developer: keys, rules and runbooks. Admin: members, notifications and settings.">
                <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
                  {ROLES.filter((r) => r !== "owner").map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <div className="form-actions">
              <button type="submit" className="btn btn-primary" disabled={pending || !email.trim()}>
                <UserPlus size={15} aria-hidden="true" />
                <span>Send invitation</span>
              </button>
            </div>
          </form>

          <DataState loading={invitations.loading} error={invitations.error} onRetry={invitations.reload} loadingLabel="LOADING INVITATIONS...">
            {invitations.data && invitations.data.length === 0 ? (
              <div className="glass-card muted small">No pending invitations.</div>
            ) : (
              <div className="glass-card table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Email</th>
                      <th>Role</th>
                      <th>Sent</th>
                      <th>Expires</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(invitations.data ?? []).map((inv) => (
                      <tr key={inv.id}>
                        <td className="mono small">{inv.email}</td>
                        <td>
                          <RoleBadge role={inv.role} />
                        </td>
                        <td className="mono small">{formatDateTime(inv.created_at)}</td>
                        <td className="mono small">{formatDateTime(inv.expires_at)}</td>
                        <td>
                          <ConfirmButton
                            label="Revoke"
                            confirmLabel="Revoke invitation"
                            message={`Revoke the invitation for ${inv.email}? The link they received stops working.`}
                            onConfirm={async () => void (await mutate(() => api.delete(`${orgPath}/invitations/${inv.id}`)))}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </DataState>
        </Section>
      ) : (
        <p className="muted small">Inviting people and changing roles requires the admin role.</p>
      )}

      {created?.accept_url && (
        <SecretModal title="Invitation created" label="invitation link" secret={created.accept_url} onClose={() => setCreated(null)}>
          <p className="small muted">
            An email with this link was queued for {created.email}. If email delivery is not configured on this deployment, send the link yourself. It expires {formatDateTime(created.expires_at)} and can be
            used once.
          </p>
        </SecretModal>
      )}
    </div>
  );
}
