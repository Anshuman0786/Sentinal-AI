import React, { useEffect, useState } from "react";
import { Settings } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/http";
import { NoOrganization, Section, useMutation } from "../../components/settings";
import { ConfirmButton, CopyButton, DataState, ErrorAlert, Field, PageHeader, Pagination } from "../../components/ui";
import { useAuth } from "../../context/AuthContext";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime, formatRelative } from "../../lib/format";
import type { MembershipInfo, Paged, Project } from "../../types";

interface AuditEntry {
  id: string;
  action: string;
  user_email: string | null;
  target_type: string | null;
  target_id: string | null;
  ip: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

const ENV_KINDS = ["development", "staging", "production"];
const settingText = (project: Project, key: string) => (typeof project.settings[key] === "number" ? String(project.settings[key]) : "");

function OrganizationSection({ org, orgPath }: { org: MembershipInfo; orgPath: string }) {
  const { can } = useWorkspace();
  const { refresh } = useAuth();
  const { mutate, pending, error } = useMutation();
  const [name, setName] = useState(org.org_name);
  useEffect(() => setName(org.org_name), [org.org_name]);
  const rename = (event: React.FormEvent) => {
    event.preventDefault();
    void mutate(async () => {
      await api.patch(orgPath, { name: name.trim() });
      await refresh();
    });
  };
  return (
    <Section title="Organization">
      <form className="glass-card stack" onSubmit={rename}>
        {error && <ErrorAlert message={error} />}
        <div className="form-grid">
          <Field label="Name" hint={can("admin") ? "2 to 128 characters." : "Only admins and owners can rename the organization."}>
            <input value={name} onChange={(e) => setName(e.target.value)} disabled={!can("admin")} required minLength={2} maxLength={128} />
          </Field>
        </div>
        <dl className="key-value">
          <dt>Slug</dt>
          <dd>
            {org.org_slug} <CopyButton value={org.org_slug} label="Copy slug" />
          </dd>
          <dt>Organization ID</dt>
          <dd>
            {org.org_id} <CopyButton value={org.org_id} label="Copy organization ID" />
          </dd>
        </dl>
        {can("admin") && (
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={pending || name.trim() === org.org_name || name.trim().length < 2}>
              Save name
            </button>
          </div>
        )}
      </form>
    </Section>
  );
}

function ProjectEditor({ project, orgPath }: { project: Project; orgPath: string }) {
  const { reloadProjects, can } = useWorkspace();
  const base = `${orgPath}/projects/${project.id}`;
  const { mutate, pending, error } = useMutation(reloadProjects);
  const [description, setDescription] = useState(project.description);
  const [sensitivity, setSensitivity] = useState(settingText(project, "sensitivity"));
  const [cooldown, setCooldown] = useState(settingText(project, "cooldown_buckets"));
  const [autoResolve, setAutoResolve] = useState(Boolean(project.settings.auto_resolve));
  const [autoResolveSeconds, setAutoResolveSeconds] = useState(settingText(project, "auto_resolve_seconds"));
  const [envName, setEnvName] = useState("");
  const [envKind, setEnvKind] = useState("development");
  const canEdit = can("developer");

  const save = (event: React.FormEvent) => {
    event.preventDefault();
    // Blank numeric fields are left out so the server keeps its current value.
    const settings: Record<string, number | boolean> = { auto_resolve: autoResolve };
    if (sensitivity) settings.sensitivity = Number(sensitivity);
    if (cooldown) settings.cooldown_buckets = Number(cooldown);
    if (autoResolveSeconds) settings.auto_resolve_seconds = Number(autoResolveSeconds);
    void mutate(() => api.patch(base, { description, settings }));
  };
  const addEnvironment = (event: React.FormEvent) => {
    event.preventDefault();
    void mutate(async () => {
      await api.post(`${base}/environments`, { name: envName.trim(), kind: envKind });
      setEnvName("");
    });
  };

  return (
    <div className="glass-card stack">
      <h3 className="section-heading">Selected project: {project.name}</h3>
      {error && <ErrorAlert message={error} />}
      <form className="stack" onSubmit={save}>
        <Field label="Description">
          <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} disabled={!canEdit} maxLength={2000} />
        </Field>
        <div className="form-grid">
          <Field label="Detection sensitivity" hint="0.25 to 4. Higher is more sensitive: smaller deviations raise anomalies. Blank keeps the current value.">
            <input type="number" min={0.25} max={4} step={0.05} value={sensitivity} onChange={(e) => setSensitivity(e.target.value)} disabled={!canEdit} />
          </Field>
          <Field label="Cooldown (intervals)" hint="0 to 240 aggregation intervals a signal must stay normal before its open anomaly is closed.">
            <input type="number" min={0} max={240} step={1} value={cooldown} onChange={(e) => setCooldown(e.target.value)} disabled={!canEdit} />
          </Field>
          <Field label="Auto-resolve after (seconds)" hint="60 to 86,400 seconds of recovered signals before an incident is resolved automatically.">
            <input type="number" min={60} max={86400} step={1} value={autoResolveSeconds} onChange={(e) => setAutoResolveSeconds(e.target.value)} disabled={!canEdit || !autoResolve} />
          </Field>
        </div>
        <label className="checkbox-row">
          <input type="checkbox" checked={autoResolve} onChange={(e) => setAutoResolve(e.target.checked)} disabled={!canEdit} />
          <span>Resolve incidents automatically once their signals recover</span>
        </label>
        {canEdit && (
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={pending}>
              Save project settings
            </button>
          </div>
        )}
      </form>

      {canEdit && (
        <form className="stack" onSubmit={addEnvironment} aria-label="Add environment">
          <div className="form-grid">
            <Field label="New environment name" hint="Letters, digits, hyphens and underscores. A project can have up to 10 environments.">
              <input value={envName} onChange={(e) => setEnvName(e.target.value)} required minLength={2} maxLength={64} pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]*" />
            </Field>
            <Field label="Kind">
              <select value={envKind} onChange={(e) => setEnvKind(e.target.value)}>
                {ENV_KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {kind}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn btn-secondary" disabled={pending || envName.trim().length < 2}>
              Add environment
            </button>
            {can("admin") && (
              <ConfirmButton
                label="Archive project"
                confirmLabel="Archive project"
                message={`Archive "${project.name}"? All of its ingestion keys are revoked immediately, so its applications stop sending telemetry. Stored telemetry is removed as it passes the retention period.`}
                onConfirm={async () => void (await mutate(() => api.delete(base)))}
              />
            )}
          </div>
        </form>
      )}
    </div>
  );
}

function ProjectsSection({ orgPath }: { orgPath: string }) {
  const { projects, project, projectsLoading, projectsError, reloadProjects, setProject, can } = useWorkspace();
  const { mutate, pending, error } = useMutation(reloadProjects);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = (event: React.FormEvent) => {
    event.preventDefault();
    void mutate(async () => {
      const created = await api.post<Project>(`${orgPath}/projects`, { name: name.trim(), description });
      setProject(created.id);
      setName("");
      setDescription("");
    });
  };
  return (
    <Section title="Projects">
      <DataState loading={projectsLoading} error={projectsError} onRetry={reloadProjects} loadingLabel="LOADING PROJECTS...">
        {projects.length === 0 ? (
          <div className="glass-card muted small">No projects yet. {can("developer") ? "Create one below to get an environment and ingestion keys." : "Ask a developer or admin to create one."}</div>
        ) : (
          <div className="glass-card table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Project</th>
                  <th>Environments</th>
                  <th>Created</th>
                  <th>Selection</th>
                </tr>
              </thead>
              <tbody>
                {projects.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <strong>{p.name}</strong> {p.is_demo && <span className="badge badge-neutral">Demo</span>}
                      <div className="muted small">{p.description || p.slug}</div>
                    </td>
                    <td className="small">
                      {p.environments.length === 0
                        ? "None"
                        : p.environments.map((e) => `${e.name} (${e.kind}, ${e.connected ? "receiving" : e.last_event_at ? `last event ${formatRelative(e.last_event_at)}` : "no telemetry yet"})`).join("; ")}
                    </td>
                    <td className="mono small">{formatDateTime(p.created_at)}</td>
                    <td>
                      {p.id === project?.id ? (
                        <span className="badge badge-accent">Selected</span>
                      ) : (
                        <button type="button" className="btn btn-secondary btn-compact" onClick={() => setProject(p.id)}>
                          Select
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </DataState>
      {project && <ProjectEditor key={project.id} project={project} orgPath={orgPath} />}
      {can("developer") && (
        <form className="glass-card stack" onSubmit={create} aria-label="Create project">
          <h3 className="section-heading">Create a project</h3>
          {error && <ErrorAlert message={error} />}
          <div className="form-grid">
            <Field label="Name" hint="2 to 128 characters. The number of projects is limited by your plan.">
              <input value={name} onChange={(e) => setName(e.target.value)} required minLength={2} maxLength={128} />
            </Field>
            <Field label="Description">
              <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
            </Field>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={pending || name.trim().length < 2}>
              Create project
            </button>
          </div>
        </form>
      )}
    </Section>
  );
}

function AuditLogSection({ orgPath }: { orgPath: string }) {
  const [draft, setDraft] = useState("");
  const [action, setAction] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<Paged<AuditEntry>>(`${orgPath}/audit-logs`, { limit: 25, offset, action });
  return (
    <Section
      title="Audit log"
      actions={
        <form
          className="filters"
          onSubmit={(e) => {
            e.preventDefault();
            setAction(draft.trim());
            setOffset(0);
          }}
        >
          <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Action prefix, e.g. api_key." aria-label="Filter by action prefix" />
          <button type="submit" className="btn btn-secondary btn-compact">
            Filter
          </button>
        </form>
      }
    >
      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING AUDIT LOG..."
        empty={data !== null && data.items.length === 0}
        emptyTitle="No audit entries"
        emptyBody={action ? `No recorded action starts with "${action}". Clear the filter to see everything.` : "Security-relevant changes in this organization are recorded here as they happen."}
      >
        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Action</th>
                <th>Actor</th>
                <th>Target</th>
                <th>IP address</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {(data?.items ?? []).map((entry) => (
                <tr key={entry.id}>
                  <td className="mono small">{formatDateTime(entry.created_at)}</td>
                  <td className="mono small">{entry.action}</td>
                  <td className="small">{entry.user_email ?? <span className="muted">System or deleted user</span>}</td>
                  <td className="mono small">{entry.target_type ? `${entry.target_type} ${entry.target_id?.slice(0, 8) ?? ""}` : "—"}</td>
                  <td className="mono small">{entry.ip ?? "—"}</td>
                  <td className="mono small cell-truncate">{Object.keys(entry.data).length ? JSON.stringify(entry.data) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {data && <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />}
      </DataState>
    </Section>
  );
}

function DangerZone({ org, orgPath }: { org: MembershipInfo; orgPath: string }) {
  const { refresh } = useAuth();
  const navigate = useNavigate();
  const { mutate, error } = useMutation();
  const [typed, setTyped] = useState("");
  const remove = () =>
    mutate(async () => {
      await api.delete(orgPath, { confirm: typed });
      await refresh();
      navigate("/app");
    });
  return (
    <Section title="Danger zone">
      <div className="glass-card stack danger-zone">
        <p>
          Deleting <strong>{org.org_name}</strong> permanently removes its projects, telemetry, incidents, reports, keys and members. This cannot be undone.
        </p>
        {error && <ErrorAlert message={error} />}
        <div className="form-grid">
          <Field label={`Type the slug "${org.org_slug}" to enable deletion`}>
            <input value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />
          </Field>
        </div>
        <div className="form-actions">
          <ConfirmButton
            label="Delete organization"
            confirmLabel="Delete permanently"
            className="btn btn-danger"
            disabled={typed !== org.org_slug}
            message={`Permanently delete ${org.org_name} and all of its data? There is no way to restore it.`}
            onConfirm={async () => void (await remove())}
          />
        </div>
      </div>
    </Section>
  );
}

export default function OrgSettingsPage() {
  const { org, orgPath, can } = useWorkspace();
  if (!orgPath || !org) return <NoOrganization />;
  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org.org_name} / CONFIGURATION`.toUpperCase()}
        title="Organization settings"
        description="Organization identity, projects and their detection settings, and the audit trail."
        icon={<Settings size={14} aria-hidden="true" />}
      />
      <OrganizationSection key={org.org_id} org={org} orgPath={orgPath} />
      <ProjectsSection orgPath={orgPath} />
      {can("admin") ? <AuditLogSection key={orgPath} orgPath={orgPath} /> : <p className="muted small">The audit log is visible to admins and owners.</p>}
      {org.role === "owner" && <DangerZone key={org.org_id} org={org} orgPath={orgPath} />}
    </div>
  );
}
