import { ArrowUpCircle, Boxes, Undo2 } from "lucide-react";
import { api } from "../../api/http";
import { NoOrganization, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { DETECTOR_LABELS, formatDateTime, formatNumber } from "../../lib/format";

interface ModelVersion {
  id: string;
  kind: string;
  scope: string | null;
  env_id: string | null;
  version: string;
  stage: "candidate" | "production" | "archived" | "rejected" | string;
  training_rows: number;
  dataset_hash: string;
  metrics: Record<string, unknown>;
  notes: string | null;
  created_at: string;
  promoted_at: string | null;
  /** Platform-wide model, not trained on this organization's data. */
  shared: boolean;
}

const STAGE_CLASS: Record<string, string> = {
  production: "status-resolved",
  candidate: "badge-accent",
  archived: "badge-neutral",
  rejected: "sev-critical",
};
const KEY_METRICS = ["holdout_flag_rate", "threshold", "decision"];

function metricText(value: unknown): string {
  if (typeof value === "number") return formatNumber(value, 4);
  if (typeof value === "string" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

/** Key metrics first, then any other scalar metric the trainer recorded. */
function orderedMetrics(metrics: Record<string, unknown>): Array<[string, unknown]> {
  const rest = Object.keys(metrics).filter((k) => !KEY_METRICS.includes(k) && metrics[k] !== null && typeof metrics[k] !== "object");
  return [...KEY_METRICS.filter((k) => k in metrics), ...rest].map((k) => [k, metrics[k]]);
}

export default function ModelsPage() {
  const { org, orgPath, projects, can } = useWorkspace();
  const { data, error, loading, reload } = useApi<{ items: ModelVersion[] }>(orgPath ? `${orgPath}/models` : null);
  const { mutate, error: actionError } = useMutation(reload);

  if (!orgPath) return <NoOrganization />;
  const isAdmin = can("admin");
  const envLabel = (id: string | null) => {
    if (!id) return null;
    for (const p of projects) {
      const env = p.environments.find((e) => e.id === id);
      if (env) return `${p.name} / ${env.name}`;
    }
    return null;
  };

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org?.org_name ?? ""} / DETECTION`.toUpperCase()}
        title="Models"
        description="Every model version trained for this organization, with its training data size, hold-out metrics and lifecycle stage."
        icon={<Boxes size={14} aria-hidden="true" />}
      />

      <div className="notice" role="note">
        <strong>Promotion policy.</strong> Each service gets its own Isolation Forest model, trained only on that service's history. A candidate is rejected if it flags more than 5% of held-out recent
        data. It replaces the production model only if it is not worse on the hold-out, or if the production model has drifted. The learned root-cause ranker is never promoted automatically.
        {isAdmin ? " Admins can promote a candidate or archived version, or roll production back to the previously promoted version." : " Manual promotion and rollback require the admin role."}
      </div>

      {actionError && <ErrorAlert message={actionError} />}

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING MODEL REGISTRY..."
        empty={data !== null && data.items.length === 0}
        emptyTitle="No models trained yet"
        emptyBody="Models are trained automatically once a service has enough telemetry history. Until then, detection uses rolling baselines and cold-start thresholds."
      >
        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Kind</th>
                <th>Scope</th>
                <th>Version</th>
                <th>Stage</th>
                <th className="num">Training rows</th>
                <th>Metrics</th>
                <th>Created</th>
                <th>Promoted</th>
                {isAdmin && <th>Actions</th>}
              </tr>
            </thead>
            <tbody>
              {(data?.items ?? []).map((m) => {
                const metrics = orderedMetrics(m.metrics);
                return (
                  <tr key={m.id}>
                    <td>
                      {DETECTOR_LABELS[m.kind] ?? m.kind.replace(/_/g, " ")}
                      {m.shared && <div className="muted small">Platform-wide, read-only</div>}
                    </td>
                    <td>
                      {m.scope ? <span className="mono">{m.scope}</span> : <span className="muted">All services</span>}
                      {envLabel(m.env_id) && <div className="muted small">{envLabel(m.env_id)}</div>}
                    </td>
                    <td className="mono small">{m.version}</td>
                    <td>
                      <span className={`badge ${STAGE_CLASS[m.stage] ?? "badge-neutral"}`}>{m.stage}</span>
                    </td>
                    <td className="num">{m.training_rows.toLocaleString()}</td>
                    <td>
                      {metrics.length === 0 ? (
                        <span className="muted small">None recorded</span>
                      ) : (
                        <dl className="metric-list">
                          {metrics.map(([key, value]) => (
                            <div key={key}>
                              <dt>{key.replace(/_/g, " ")}</dt>
                              <dd>{metricText(value)}</dd>
                            </div>
                          ))}
                        </dl>
                      )}
                    </td>
                    <td className="mono small">{formatDateTime(m.created_at)}</td>
                    <td className="mono small">{m.promoted_at ? formatDateTime(m.promoted_at) : "Never"}</td>
                    {isAdmin && (
                      <td>
                        {m.shared ? (
                          <span className="muted small">Managed by the platform</span>
                        ) : m.stage === "production" ? (
                          <ConfirmButton
                            label="Roll back"
                            confirmLabel="Roll back"
                            icon={<Undo2 size={13} aria-hidden="true" />}
                            message={`Archive ${m.version} and restore the previously promoted model for ${m.scope ?? "this scope"}? Detection switches to the restored model.`}
                            onConfirm={async () => void (await mutate(() => api.post(`${orgPath}/models/${m.id}/rollback`)))}
                          />
                        ) : m.stage === "candidate" || m.stage === "archived" ? (
                          <ConfirmButton
                            label="Promote"
                            confirmLabel="Promote to production"
                            className="btn btn-secondary btn-compact"
                            icon={<ArrowUpCircle size={13} aria-hidden="true" />}
                            message={`Promote ${m.version} to production for ${m.scope ?? "this scope"}? It replaces the current production model, bypassing the automatic policy.`}
                            onConfirm={async () => void (await mutate(() => api.post(`${orgPath}/models/${m.id}/promote`)))}
                          />
                        ) : (
                          <span className="muted small">No action for a {m.stage} model</span>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </DataState>
    </div>
  );
}
