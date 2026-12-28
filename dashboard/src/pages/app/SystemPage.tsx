import { AlertTriangle, RefreshCw, Server } from "lucide-react";
import { NoOrganization, RoleNotice, Section } from "../../components/settings";
import { DataState, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDuration, formatRelative, formatTime } from "../../lib/format";

interface Worker {
  kind: string;
  name: string;
  healthy: boolean;
  last_beat_at: string;
  info: Record<string, unknown> | null;
}
interface SystemStatus {
  bucket_seconds: number;
  llm_provider: string;
  embedding_provider: string;
  email_configured: boolean;
  workers: Worker[];
}

function infoText(value: unknown): string {
  if (typeof value === "number") return Number.isInteger(value) ? value.toLocaleString() : value.toFixed(3);
  if (typeof value === "string" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

export default function SystemPage() {
  const { org, orgPath, can } = useWorkspace();
  const allowed = can("admin");
  const { data, error, loading, refreshing, reload } = useApi<SystemStatus>(orgPath && allowed ? `${orgPath}/system` : null, undefined, 10_000);

  if (!orgPath) return <NoOrganization />;
  const unhealthy = data?.workers.filter((w) => !w.healthy).length ?? 0;

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org?.org_name ?? ""} / PLATFORM`.toUpperCase()}
        title="System status"
        description="Health of the shared processing pipeline that stores and analyses telemetry. This page contains no tenant data and refreshes every 10 seconds."
        icon={<Server size={14} aria-hidden="true" />}
        actions={
          allowed ? (
            <button type="button" className="btn btn-secondary btn-compact" onClick={reload} aria-label="Refresh now" title="Refresh now">
              <RefreshCw size={13} className={refreshing ? "spin" : ""} aria-hidden="true" />
            </button>
          ) : undefined
        }
      />

      {!allowed ? (
        <RoleNotice needs="admin">Pipeline status is visible to organization admins and owners.</RoleNotice>
      ) : (
        <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING SYSTEM STATUS...">
          {data && (
            <>
              <Section title="Pipeline workers">
                {data.workers.length === 0 ? (
                  <div className="notice notice--warn" role="alert">
                    <AlertTriangle size={14} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> No worker has reported a heartbeat in the last 10 minutes. The pipeline workers are not running, so
                    incoming telemetry will not be analysed and no incidents will be opened. Start the worker services of this deployment, then refresh.
                  </div>
                ) : (
                  <>
                    {unhealthy > 0 && (
                      <div className="notice notice--warn" role="alert">
                        <AlertTriangle size={14} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> {unhealthy} of {data.workers.length} workers missed their heartbeat (none for more than 90 seconds).
                        Telemetry handled by them may be delayed.
                      </div>
                    )}
                    <div className="glass-card table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Kind</th>
                            <th>Instance</th>
                            <th>Health</th>
                            <th>Last heartbeat</th>
                            <th>Reported state</th>
                          </tr>
                        </thead>
                        <tbody>
                          {data.workers.map((w) => {
                            const info = Object.entries(w.info ?? {});
                            return (
                              <tr key={`${w.kind}/${w.name}`}>
                                <td>{w.kind.replace(/_/g, " ")}</td>
                                <td className="mono small">{w.name}</td>
                                <td>
                                  <span className={`badge ${w.healthy ? "health-healthy" : "health-failing"}`}>
                                    <span className="health-dot" aria-hidden="true" />
                                    {w.healthy ? "Healthy" : "Not responding"}
                                  </span>
                                </td>
                                <td className="mono small">
                                  {formatRelative(w.last_beat_at)} <span className="muted">({formatTime(w.last_beat_at)})</span>
                                </td>
                                <td>
                                  {info.length === 0 ? (
                                    <span className="muted small">Nothing reported</span>
                                  ) : (
                                    <dl className="metric-list">
                                      {info.map(([key, value]) => (
                                        <div key={key}>
                                          <dt>{key.replace(/_/g, " ")}</dt>
                                          <dd>{infoText(value)}</dd>
                                        </div>
                                      ))}
                                    </dl>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </Section>

              <Section title="Configuration">
                <div className="glass-card">
                  <dl className="key-value">
                    <dt>Aggregation interval</dt>
                    <dd>{formatDuration(data.bucket_seconds * 1000)}</dd>
                    <dt>LLM provider</dt>
                    <dd>{data.llm_provider || "none"}</dd>
                    <dt>Embedding provider</dt>
                    <dd>{data.embedding_provider || "none"}</dd>
                    <dt>Email delivery</dt>
                    <dd>{data.email_configured ? "SMTP configured" : "Not configured - emails are not sent"}</dd>
                  </dl>
                </div>
              </Section>
            </>
          )}
        </DataState>
      )}
    </div>
  );
}
