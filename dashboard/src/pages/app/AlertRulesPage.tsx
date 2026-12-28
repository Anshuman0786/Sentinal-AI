import React, { useState } from "react";
import { BellRing, Pencil, Plus } from "lucide-react";
import { api } from "../../api/http";
import { NoOrganization, NoProject, RoleNotice, SEVERITIES, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, Field, Modal, PageHeader, SeverityBadge } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDuration, signalLabel } from "../../lib/format";
import type { Severity } from "../../types";

interface AlertRule {
  id: string;
  env_id: string | null;
  name: string;
  service: string | null;
  signal: string;
  comparator: "gt" | "lt";
  threshold: number;
  for_buckets: number;
  severity: Severity;
  enabled: boolean;
}

interface RulesResponse {
  items: AlertRule[];
  signals: string[];
  bucket_seconds: number;
}

interface RuleForm {
  id: string | null;
  name: string;
  env_id: string;
  service: string;
  signal: string;
  metric: string;
  comparator: "gt" | "lt";
  threshold: string;
  for_buckets: string;
  severity: Severity;
  enabled: boolean;
}

const CUSTOM = "__custom_metric__";

function unitHint(signal: string): string {
  if (signal === CUSTOM) return "In the unit the metric is reported in.";
  if (signal === "error_rate") return "A ratio between 0 and 1 (0.05 = 5% of requests failing).";
  if (signal.startsWith("latency")) return "Milliseconds.";
  return "Events per second.";
}

function toBody(form: RuleForm) {
  return {
    name: form.name.trim(),
    env_id: form.env_id || null,
    service: form.service.trim() || null,
    signal: form.signal === CUSTOM ? `metric:${form.metric.trim()}` : form.signal,
    comparator: form.comparator,
    threshold: Number(form.threshold),
    for_buckets: Number(form.for_buckets),
    severity: form.severity,
    enabled: form.enabled,
  };
}

export default function AlertRulesPage() {
  const { orgPath, project, can } = useWorkspace();
  const base = orgPath && project ? `${orgPath}/projects/${project.id}/alert-rules` : null;
  const { data, error, loading, reload } = useApi<RulesResponse>(base);
  const { mutate, pending, error: actionError, clearError } = useMutation(reload);
  const [form, setForm] = useState<RuleForm | null>(null);

  if (!orgPath) return <NoOrganization />;
  if (!project || !base) return <NoProject />;
  const canEdit = can("developer");
  const signals = data?.signals ?? [];
  const bucket = data?.bucket_seconds ?? 0;
  const envName = (id: string | null) => (id ? (project.environments.find((e) => e.id === id)?.name ?? "Removed environment") : "All environments");

  const open = (rule?: AlertRule) => {
    clearError();
    const known = rule ? signals.includes(rule.signal) : true;
    setForm({
      id: rule?.id ?? null,
      name: rule?.name ?? "",
      env_id: rule?.env_id ?? "",
      service: rule?.service ?? "",
      signal: rule ? (known ? rule.signal : CUSTOM) : (signals[0] ?? CUSTOM),
      metric: rule && !known ? rule.signal.replace(/^metric:/, "") : "",
      comparator: rule?.comparator ?? "gt",
      threshold: rule ? String(rule.threshold) : "",
      for_buckets: String(rule?.for_buckets ?? 2),
      severity: rule?.severity ?? "high",
      enabled: rule?.enabled ?? true,
    });
  };
  const set = <K extends keyof RuleForm>(key: K, value: RuleForm[K]) => setForm((f) => (f ? { ...f, [key]: value } : f));
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!form) return;
    const ok = await mutate(() => (form.id ? api.put(`${base}/${form.id}`, toBody(form)) : api.post(base, toBody(form))));
    if (ok) setForm(null);
  };
  const toggle = (rule: AlertRule) => mutate(() => api.put(`${base}/${rule.id}`, { ...rule, enabled: !rule.enabled }));

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project.name} / DETECTION`.toUpperCase()}
        title="Alert rules"
        description="Fixed thresholds that raise an anomaly when a signal stays beyond a limit. They run alongside the automatic baseline detectors."
        icon={<BellRing size={14} aria-hidden="true" />}
        actions={
          canEdit && data ? (
            <button type="button" className="btn btn-primary" onClick={() => open()}>
              <Plus size={15} aria-hidden="true" />
              <span>New rule</span>
            </button>
          ) : undefined
        }
      />

      {!canEdit && <RoleNotice needs="developer">Alert rules are read-only for your role.</RoleNotice>}
      {actionError && !form && <ErrorAlert message={actionError} />}

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING ALERT RULES..."
        empty={data !== null && data.items.length === 0}
        emptyTitle="No alert rules"
        emptyBody={
          canEdit
            ? "This project relies on automatic detection only. Add a rule to be alerted when a signal crosses a threshold you choose."
            : "This project relies on automatic detection only. A developer or admin can add threshold rules."
        }
      >
        {data && (
          <>
            <p className="muted small">
              Rules are evaluated once per aggregation interval ({formatDuration(bucket * 1000)}). A rule fires after its condition has held for the configured number of consecutive intervals.
            </p>
            <div className="glass-card table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Environment</th>
                    <th>Service</th>
                    <th>Condition</th>
                    <th>For</th>
                    <th>Severity</th>
                    <th>State</th>
                    {canEdit && <th>Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((rule) => (
                    <tr key={rule.id}>
                      <td>{rule.name}</td>
                      <td>{envName(rule.env_id)}</td>
                      <td>{rule.service ? <span className="mono">{rule.service}</span> : <span className="muted">Every service</span>}</td>
                      <td className="mono small">
                        {signalLabel(rule.signal)} {rule.comparator === "gt" ? ">" : "<"} {rule.threshold}
                      </td>
                      <td className="mono small">
                        {rule.for_buckets} × {formatDuration(bucket * 1000)}
                      </td>
                      <td>
                        <SeverityBadge severity={rule.severity} />
                      </td>
                      <td>{rule.enabled ? <span className="badge status-resolved">Enabled</span> : <span className="badge badge-neutral">Disabled</span>}</td>
                      {canEdit && (
                        <td>
                          <div className="inline-actions">
                            <button type="button" className="btn btn-secondary btn-compact" disabled={pending} onClick={() => void toggle(rule)}>
                              {rule.enabled ? "Disable" : "Enable"}
                            </button>
                            <button type="button" className="btn btn-secondary btn-compact" onClick={() => open(rule)}>
                              <Pencil size={13} aria-hidden="true" />
                              <span>Edit</span>
                            </button>
                            <ConfirmButton
                              label="Delete"
                              confirmLabel="Delete rule"
                              message={`Delete the alert rule "${rule.name}"? Anomalies it already raised are kept.`}
                              onConfirm={async () => void (await mutate(() => api.delete(`${base}/${rule.id}`)))}
                            />
                          </div>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </DataState>

      {form && (
        <Modal title={form.id ? "Edit alert rule" : "New alert rule"} onClose={() => setForm(null)}>
          <form className="stack" onSubmit={save}>
            <div className="form-grid">
              <Field label="Name">
                <input value={form.name} onChange={(e) => set("name", e.target.value)} required maxLength={128} />
              </Field>
              <Field label="Environment">
                <select value={form.env_id} onChange={(e) => set("env_id", e.target.value)}>
                  <option value="">All environments</option>
                  {project.environments.map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Service" hint="Leave blank to apply the rule to every service.">
                <input value={form.service} onChange={(e) => set("service", e.target.value)} maxLength={128} />
              </Field>
              <Field label="Signal">
                <select value={form.signal} onChange={(e) => set("signal", e.target.value)}>
                  {signals.map((s) => (
                    <option key={s} value={s}>
                      {signalLabel(s)}
                    </option>
                  ))}
                  <option value={CUSTOM}>Custom metric</option>
                </select>
              </Field>
              {form.signal === CUSTOM && (
                <Field label="Metric name" hint="The OpenTelemetry metric name exactly as your application reports it.">
                  <input value={form.metric} onChange={(e) => set("metric", e.target.value)} required maxLength={150} />
                </Field>
              )}
              <Field label="Comparator">
                <select value={form.comparator} onChange={(e) => set("comparator", e.target.value as "gt" | "lt")}>
                  <option value="gt">Greater than</option>
                  <option value="lt">Less than</option>
                </select>
              </Field>
              <Field label="Threshold" hint={unitHint(form.signal)}>
                <input type="number" step="any" value={form.threshold} onChange={(e) => set("threshold", e.target.value)} required />
              </Field>
              <Field label="For (intervals)" hint={`Consecutive ${formatDuration(bucket * 1000)} intervals the condition must hold (1 to 60).`}>
                <input type="number" min={1} max={60} step={1} value={form.for_buckets} onChange={(e) => set("for_buckets", e.target.value)} required />
              </Field>
              <Field label="Severity">
                <select value={form.severity} onChange={(e) => set("severity", e.target.value as Severity)}>
                  {SEVERITIES.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <label className="checkbox-row">
              <input type="checkbox" checked={form.enabled} onChange={(e) => set("enabled", e.target.checked)} />
              <span>Enabled</span>
            </label>
            {actionError && <ErrorAlert message={actionError} />}
            <div className="form-actions">
              <button type="submit" className="btn btn-primary" disabled={pending}>
                {form.id ? "Save changes" : "Create rule"}
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => setForm(null)}>
                Cancel
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
