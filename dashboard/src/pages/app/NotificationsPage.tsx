import React, { useState } from "react";
import { Send } from "lucide-react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../../api/http";
import { NoOrganization, RoleNotice, SecretModal, SEVERITIES, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, Field, PageHeader, SeverityBadge, Tabs } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime } from "../../lib/format";
import type { Severity } from "../../types";

type ChannelKind = "email" | "webhook" | "slack";
interface Channel {
  id: string;
  kind: ChannelKind;
  name: string;
  enabled: boolean;
  config: { recipients?: string[]; host?: string | null };
  signing_secret: string | null;
}
interface RoutingRule {
  id: string;
  channel_id: string;
  project_id: string | null;
  env_id: string | null;
  min_severity: Severity;
  events: string[];
  enabled: boolean;
}
interface ChannelsResponse {
  channels: Channel[];
  rules: RoutingRule[];
  events: string[];
  email_configured: boolean;
}
interface Delivery {
  id: string;
  channel: string;
  kind: string;
  event: string;
  status: string;
  attempts: number;
  last_error: string | null;
  response_status: number | null;
  incident_id: string | null;
  title: string | null;
  created_at: string;
  sent_at: string | null;
}
interface TestResult {
  ok: boolean;
  status?: number;
  error?: string;
}
interface SectionProps {
  data: ChannelsResponse;
  orgPath: string;
  reload: () => void;
}
type TabId = "channels" | "rules" | "deliveries";

function ChannelsSection({ data, orgPath, reload }: SectionProps) {
  const base = `${orgPath}/notification-channels`;
  const { mutate, pending, error } = useMutation(reload);
  const [kind, setKind] = useState<ChannelKind>("email");
  const [name, setName] = useState("");
  const [recipients, setRecipients] = useState("");
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const [tests, setTests] = useState<Record<string, string>>({});

  const create = (event: React.FormEvent) => {
    event.preventDefault();
    const body = kind === "email" ? { kind, name, recipients: recipients.split(/[\s,;]+/).filter(Boolean) } : { kind, name, url: url.trim() };
    void mutate(async () => {
      const created = await api.post<Channel>(base, body);
      setSecret(created.signing_secret);
      setName("");
      setRecipients("");
      setUrl("");
    });
  };
  const sendTest = async (channel: Channel) => {
    setTests((t) => ({ ...t, [channel.id]: "Sending…" }));
    let message: string;
    try {
      const result = await api.post<TestResult>(`${base}/${channel.id}/test`);
      if (result.ok) message = result.status ? `Delivered (HTTP ${result.status})` : "Delivered";
      else message = `Failed: ${result.error ?? `HTTP ${result.status}`}`;
    } catch (err) {
      message = `Failed: ${errorMessage(err)}`;
    }
    setTests((t) => ({ ...t, [channel.id]: message }));
  };

  return (
    <div className="stack">
      {error && <ErrorAlert message={error} />}
      <form className="glass-card stack" onSubmit={create} aria-label="Create channel">
        <div className="form-grid">
          <Field label="Type">
            <select value={kind} onChange={(e) => setKind(e.target.value as ChannelKind)}>
              <option value="email">Email</option>
              <option value="webhook">Webhook (signed HTTP POST)</option>
              <option value="slack">Slack incoming webhook</option>
            </select>
          </Field>
          <Field label="Name">
            <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={96} />
          </Field>
          {kind === "email" ? (
            <Field label="Recipients" hint="Up to 20 addresses, separated by commas.">
              <input value={recipients} onChange={(e) => setRecipients(e.target.value)} required />
            </Field>
          ) : (
            <Field label={kind === "slack" ? "Slack webhook URL" : "Webhook URL"} hint="Stored encrypted. Only the host name is shown after saving.">
              <input type="url" value={url} onChange={(e) => setUrl(e.target.value)} required maxLength={1000} />
            </Field>
          )}
        </div>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={pending}>
            Add channel
          </button>
        </div>
      </form>

      {data.channels.length === 0 ? (
        <div className="glass-card muted small">No channels yet. Add one above, then create a routing rule so incidents are sent to it.</div>
      ) : (
        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Type</th>
                <th>Destination</th>
                <th>State</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {data.channels.map((c) => (
                <tr key={c.id}>
                  <td>{c.name}</td>
                  <td>
                    <span className="badge badge-neutral">{c.kind}</span>
                  </td>
                  <td className="mono small">{c.kind === "email" ? (c.config.recipients ?? []).join(", ") : (c.config.host ?? "—")}</td>
                  <td>{c.enabled ? <span className="badge status-resolved">Enabled</span> : <span className="badge badge-neutral">Disabled</span>}</td>
                  <td>
                    <div className="inline-actions">
                      <button type="button" className="btn btn-secondary btn-compact" disabled={pending} onClick={() => void mutate(() => api.patch(`${base}/${c.id}`, undefined, { enabled: !c.enabled }))}>
                        {c.enabled ? "Disable" : "Enable"}
                      </button>
                      <button type="button" className="btn btn-secondary btn-compact" onClick={() => void sendTest(c)}>
                        <Send size={13} aria-hidden="true" />
                        <span>Send test</span>
                      </button>
                      <ConfirmButton
                        label="Delete"
                        confirmLabel="Delete channel"
                        message={`Delete the channel "${c.name}"? Notifications stop being sent to it and its delivery history is removed.`}
                        onConfirm={async () => void (await mutate(() => api.delete(`${base}/${c.id}`)))}
                      />
                    </div>
                    {tests[c.id] && (
                      <div className="small muted" role="status">
                        Test: {tests[c.id]}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {secret && (
        <SecretModal title="Webhook signing secret" label="signing secret" secret={secret} onClose={() => setSecret(null)}>
          <p className="small">
            Every webhook request carries <span className="mono">X-Sentinel-Timestamp</span> and <span className="mono">X-Sentinel-Signature: sha256=&lt;hmac&gt;</span>. The signature is the HMAC-SHA256, keyed
            with this secret, of the string <span className="mono">"timestamp.body"</span> (the timestamp header value, a dot, then the raw request body). Recompute it in your receiver and reject requests
            that do not match.
          </p>
        </SecretModal>
      )}
    </div>
  );
}

function RulesSection({ data, orgPath, reload }: SectionProps) {
  const { projects } = useWorkspace();
  const { mutate, pending, error } = useMutation(reload);
  const [channelId, setChannelId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [envId, setEnvId] = useState("");
  const [minSeverity, setMinSeverity] = useState<Severity>("high");
  const [events, setEvents] = useState<string[]>([]);
  const channel = data.channels.some((c) => c.id === channelId) ? channelId : (data.channels[0]?.id ?? "");
  const environments = projects.find((p) => p.id === projectId)?.environments ?? [];
  const channelName = (id: string) => data.channels.find((c) => c.id === id)?.name ?? "Deleted channel";
  const scope = (rule: RoutingRule) => {
    if (!rule.project_id && !rule.env_id) return "All projects";
    const project = projects.find((p) => p.id === rule.project_id || p.environments.some((e) => e.id === rule.env_id));
    const env = project?.environments.find((e) => e.id === rule.env_id);
    return `${project?.name ?? "Archived project"}${rule.env_id ? ` / ${env?.name ?? "removed environment"}` : ""}`;
  };
  const create = (event: React.FormEvent) => {
    event.preventDefault();
    void mutate(() => api.post(`${orgPath}/notification-rules`, { channel_id: channel, project_id: projectId || null, env_id: envId || null, min_severity: minSeverity, events }));
  };

  if (data.channels.length === 0) return <div className="glass-card muted small">Create a channel first. Routing rules decide which incidents are sent to which channel.</div>;
  return (
    <div className="stack">
      {error && <ErrorAlert message={error} />}
      <form className="glass-card stack" onSubmit={create} aria-label="Create routing rule">
        <div className="form-grid">
          <Field label="Channel">
            <select value={channel} onChange={(e) => setChannelId(e.target.value)}>
              {data.channels.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.kind})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Project">
            <select
              value={projectId}
              onChange={(e) => {
                setProjectId(e.target.value);
                setEnvId("");
              }}
            >
              <option value="">All projects</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Environment" hint={projectId ? undefined : "Choose a project to limit the rule to one environment."}>
            <select value={envId} onChange={(e) => setEnvId(e.target.value)} disabled={!projectId}>
              <option value="">All environments</option>
              {environments.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Minimum severity">
            <select value={minSeverity} onChange={(e) => setMinSeverity(e.target.value as Severity)}>
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <fieldset className="check-group">
          <legend className="field-label">Events (none selected = all events)</legend>
          {data.events.map((name) => (
            <label className="checkbox-row" key={name}>
              <input type="checkbox" checked={events.includes(name)} onChange={(e) => setEvents((list) => (e.target.checked ? [...list, name] : list.filter((x) => x !== name)))} />
              <span>{name.replace(/_/g, " ")}</span>
            </label>
          ))}
        </fieldset>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={pending || !channel}>
            Add routing rule
          </button>
        </div>
      </form>

      {data.rules.length === 0 ? (
        <div className="glass-card muted small">No routing rules. Until one exists, no incident is sent to any channel.</div>
      ) : (
        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Channel</th>
                <th>Scope</th>
                <th>Minimum severity</th>
                <th>Events</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {data.rules.map((rule) => (
                <tr key={rule.id}>
                  <td>{channelName(rule.channel_id)}</td>
                  <td>{scope(rule)}</td>
                  <td>
                    <SeverityBadge severity={rule.min_severity} />
                  </td>
                  <td className="small">{rule.events.length ? rule.events.map((e) => e.replace(/_/g, " ")).join(", ") : "All events"}</td>
                  <td>
                    <ConfirmButton
                      label="Delete"
                      confirmLabel="Delete rule"
                      message={`Delete this routing rule for "${channelName(rule.channel_id)}"? Matching incidents will no longer be sent there.`}
                      onConfirm={async () => void (await mutate(() => api.delete(`${orgPath}/notification-rules/${rule.id}`)))}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function DeliveriesSection({ orgPath }: { orgPath: string }) {
  const { data, error, loading, reload } = useApi<{ items: Delivery[] }>(`${orgPath}/notification-deliveries`, { limit: 50 }, 15_000);
  return (
    <DataState
      loading={loading}
      error={error}
      onRetry={reload}
      loadingLabel="LOADING DELIVERIES..."
      empty={data !== null && data.items.length === 0}
      emptyTitle="No deliveries yet"
      emptyBody="A delivery is recorded each time an incident event matches a routing rule. Test messages are not recorded here."
    >
      <p className="muted small">The 50 most recent deliveries. This list refreshes every 15 seconds.</p>
      <div className="glass-card table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Created</th>
              <th>Channel</th>
              <th>Event</th>
              <th>Incident</th>
              <th>Status</th>
              <th className="num">Attempts</th>
              <th>Result</th>
            </tr>
          </thead>
          <tbody>
            {(data?.items ?? []).map((d) => (
              <tr key={d.id}>
                <td className="mono small">{formatDateTime(d.created_at)}</td>
                <td>
                  {d.channel} <span className="muted small">({d.kind})</span>
                </td>
                <td className="small">{d.event.replace(/_/g, " ")}</td>
                <td className="small">{d.incident_id ? <Link to={`/app/incidents/${d.incident_id}`}>{d.title ?? "Open incident"}</Link> : (d.title ?? "—")}</td>
                <td>
                  <span className={`badge ${d.status === "sent" ? "status-resolved" : d.status === "pending" ? "badge-neutral" : "sev-critical"}`}>{d.status}</span>
                </td>
                <td className="num">{d.attempts}</td>
                <td className="small">{d.last_error ?? (d.response_status ? `HTTP ${d.response_status}` : d.sent_at ? `Sent ${formatDateTime(d.sent_at)}` : "—")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </DataState>
  );
}

export default function NotificationsPage() {
  const { org, orgPath, can } = useWorkspace();
  const allowed = can("admin");
  const { data, error, loading, reload } = useApi<ChannelsResponse>(orgPath && allowed ? `${orgPath}/notification-channels` : null);
  const [tab, setTab] = useState<TabId>("channels");

  if (!orgPath) return <NoOrganization />;
  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org?.org_name ?? ""} / ALERTING`.toUpperCase()}
        title="Notifications"
        description="Where incident notifications are sent, and which incidents are sent where."
        icon={<Send size={14} aria-hidden="true" />}
      />
      {!allowed ? (
        <RoleNotice needs="admin">Notification channels and routing are managed by organization admins.</RoleNotice>
      ) : (
        <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING NOTIFICATION SETTINGS...">
          {data && (
            <>
              {!data.email_configured && (
                <div className="notice notice--warn" role="status">
                  Email delivery is disabled until SMTP is configured on this deployment. Email channels can be created, but messages will not be sent.
                </div>
              )}
              <Tabs<TabId>
                label="Notification settings"
                value={tab}
                onChange={setTab}
                tabs={[
                  { id: "channels", label: "Channels", count: data.channels.length },
                  { id: "rules", label: "Routing rules", count: data.rules.length },
                  { id: "deliveries", label: "Delivery history" },
                ]}
              />
              {tab === "channels" && <ChannelsSection data={data} orgPath={orgPath} reload={reload} />}
              {tab === "rules" && <RulesSection data={data} orgPath={orgPath} reload={reload} />}
              {tab === "deliveries" && <DeliveriesSection orgPath={orgPath} />}
            </>
          )}
        </DataState>
      )}
    </div>
  );
}
