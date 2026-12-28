import React, { useState } from "react";
import { KeyRound, Plus, RotateCw } from "lucide-react";
import { api } from "../../api/http";
import { NoOrganization, NoProject, RoleNotice, SecretModal, Section, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, Field, Modal, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime, formatRelative } from "../../lib/format";

interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  env_id: string;
  env_name: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  /** Plaintext, present only in the create and rotate responses. */
  key: string | null;
}

const GRACE_OPTIONS = [
  { hours: 0, label: "Revoke the old key immediately" },
  { hours: 1, label: "Keep the old key for 1 hour" },
  { hours: 24, label: "Keep the old key for 24 hours" },
  { hours: 168, label: "Keep the old key for 7 days" },
];

function keyStatus(key: ApiKey): { label: string; className: string } {
  if (key.revoked_at) return { label: "Revoked", className: "badge badge-neutral" };
  if (key.expires_at && new Date(key.expires_at).getTime() <= Date.now()) return { label: "Expired", className: "badge sev-medium" };
  return { label: "Active", className: "badge status-resolved" };
}

export default function ApiKeysPage() {
  const { orgPath, project, env, can } = useWorkspace();
  const allowed = can("developer");
  const base = orgPath && project ? `${orgPath}/projects/${project.id}/keys` : null;
  const { data, error, loading, reload } = useApi<ApiKey[]>(allowed ? base : null);
  const { mutate, pending, error: actionError } = useMutation(reload);

  const [name, setName] = useState("");
  const [chosenEnv, setChosenEnv] = useState("");
  const [expiryDays, setExpiryDays] = useState("");
  const [issued, setIssued] = useState<ApiKey | null>(null);
  const [rotating, setRotating] = useState<ApiKey | null>(null);
  const [graceHours, setGraceHours] = useState(24);

  if (!orgPath) return <NoOrganization />;
  if (!project || !base) return <NoProject />;
  const envId = project.environments.some((e) => e.id === chosenEnv) ? chosenEnv : (env?.id ?? "");

  const create = (event: React.FormEvent) => {
    event.preventDefault();
    void mutate(async () => {
      setIssued(await api.post<ApiKey>(base, { name: name.trim(), env_id: envId, expires_in_days: expiryDays ? Number(expiryDays) : null }));
      setName("");
      setExpiryDays("");
    });
  };
  const rotate = (key: ApiKey) =>
    mutate(async () => {
      const replacement = await api.post<ApiKey>(`${base}/${key.id}/rotate`, {}, { grace_hours: graceHours });
      setRotating(null);
      setIssued(replacement);
    });

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project.name} / INGESTION`.toUpperCase()}
        title="API keys"
        description="Ingestion keys authenticate OpenTelemetry exporters. Each key is bound to one environment of this project."
        icon={<KeyRound size={14} aria-hidden="true" />}
      />

      {!allowed ? (
        <RoleNotice needs="developer">Ingestion keys can be listed and managed only by developers, admins and owners.</RoleNotice>
      ) : (
        <>
          {actionError && <ErrorAlert message={actionError} />}

          <Section title="Create a key">
            {project.environments.length === 0 ? (
              <div className="glass-card muted small">This project has no environments. Add one in organization settings before creating a key.</div>
            ) : (
              <form className="glass-card stack" onSubmit={create}>
                <div className="form-grid">
                  <Field label="Name" hint="For example the service or host that will use the key.">
                    <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={96} />
                  </Field>
                  <Field label="Environment">
                    <select value={envId} onChange={(e) => setChosenEnv(e.target.value)} required>
                      {project.environments.map((e) => (
                        <option key={e.id} value={e.id}>
                          {e.name} ({e.kind})
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Expires after (days)" hint="Optional. Leave blank for a key that does not expire.">
                    <input type="number" min={1} max={3650} step={1} value={expiryDays} onChange={(e) => setExpiryDays(e.target.value)} />
                  </Field>
                </div>
                <div className="form-actions">
                  <button type="submit" className="btn btn-primary" disabled={pending || !name.trim() || !envId}>
                    <Plus size={15} aria-hidden="true" />
                    <span>Create key</span>
                  </button>
                </div>
              </form>
            )}
          </Section>

          <Section title="Keys in this project">
            <DataState
              loading={loading}
              error={error}
              onRetry={reload}
              loadingLabel="LOADING KEYS..."
              empty={data !== null && data.length === 0}
              emptyTitle="No keys yet"
              emptyBody="Create a key above and configure your OpenTelemetry exporter with it to start sending telemetry."
            >
              <div className="glass-card table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Prefix</th>
                      <th>Environment</th>
                      <th>Created</th>
                      <th>Last used</th>
                      <th>Expires</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data ?? []).map((key) => {
                      const status = keyStatus(key);
                      return (
                        <tr key={key.id}>
                          <td>{key.name}</td>
                          <td className="mono small">{key.prefix}…</td>
                          <td>{key.env_name}</td>
                          <td className="mono small">{formatDateTime(key.created_at)}</td>
                          <td className="mono small">{formatRelative(key.last_used_at)}</td>
                          <td className="mono small">{key.expires_at ? formatDateTime(key.expires_at) : "Never"}</td>
                          <td>
                            <span className={status.className}>{status.label}</span>
                          </td>
                          <td>
                            {key.revoked_at ? (
                              <span className="muted small">Revoked {formatRelative(key.revoked_at)}</span>
                            ) : (
                              <div className="inline-actions">
                                <button type="button" className="btn btn-secondary btn-compact" onClick={() => setRotating(key)}>
                                  <RotateCw size={13} aria-hidden="true" />
                                  <span>Rotate</span>
                                </button>
                                <ConfirmButton
                                  label="Revoke"
                                  confirmLabel="Revoke key"
                                  message={`Revoke "${key.name}" (${key.prefix}…)? Exporters using it will be rejected immediately. This cannot be undone.`}
                                  onConfirm={async () => void (await mutate(() => api.delete(`${base}/${key.id}`)))}
                                />
                              </div>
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
        </>
      )}

      {rotating && (
        <Modal
          title="Rotate key"
          onClose={() => setRotating(null)}
          footer={
            <>
              <button type="button" className="btn btn-secondary" onClick={() => setRotating(null)}>
                Cancel
              </button>
              <button type="button" className="btn btn-primary" disabled={pending} onClick={() => void rotate(rotating)}>
                Issue replacement key
              </button>
            </>
          }
        >
          <p>
            A replacement for <strong>{rotating.name}</strong> (<span className="mono">{rotating.prefix}…</span>) is issued for the same environment. Choose how long the old key keeps working while you
            update your exporters.
          </p>
          <Field label="Old key">
            <select value={graceHours} onChange={(e) => setGraceHours(Number(e.target.value))}>
              {GRACE_OPTIONS.map((o) => (
                <option key={o.hours} value={o.hours}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
          {actionError && <ErrorAlert message={actionError} />}
        </Modal>
      )}

      {issued?.key && (
        <SecretModal title="Your new ingestion key" label="ingestion key" secret={issued.key} onClose={() => setIssued(null)}>
          <p className="small muted">
            Key <span className="mono">{issued.prefix}…</span> for environment {issued.env_name}. Send it as <span className="mono">Authorization: Bearer &lt;key&gt;</span> from your OpenTelemetry exporter.
          </p>
        </SecretModal>
      )}
    </div>
  );
}
