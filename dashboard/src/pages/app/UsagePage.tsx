import { useState } from "react";
import { Gauge } from "lucide-react";
import { api } from "../../api/http";
import { LineChart } from "../../components/LineChart";
import { NoOrganization, Section, useMutation } from "../../components/settings";
import { ConfirmButton, DataState, ErrorAlert, Kpi, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatBytes, formatDateTime, formatNumber } from "../../lib/format";

interface Plan {
  key: string;
  name: string;
  description: string;
  max_projects: number | null;
  max_members: number | null;
  monthly_events: number | null;
  retention_days: number;
  monthly_investigations: number | null;
  max_series_per_env: number;
  ingest_requests_per_second: number;
}
interface Usage {
  plan: Plan;
  month: string;
  current: { events: number; bytes: number; llm_investigations: number; llm_input_tokens: number; llm_output_tokens: number; projects: number; members: number };
  daily: Array<{ day: string; traces?: number; logs?: number; metrics?: number; llm_investigations: number }>;
  by_project: Array<{ project: string; events: number }>;
  note: string;
}
interface Billing {
  plan_key: string;
  status: string;
  provider: string;
  current_period_end: string | null;
  plans: Plan[];
  self_service: boolean;
  provider_mode: string;
  pricing_note: string;
}
interface PlanChange {
  status: string;
  checkout_url: string | null;
  reference: string | null;
  provider: string;
}

const limitText = (limit: number | null) => (limit === null ? "Unlimited" : formatNumber(limit));

function QuotaMeter({ label, used, limit }: { label: string; used: number; limit: number | null }) {
  const ratio = limit ? Math.min(1, used / limit) : 0;
  const state = limit === null ? "No limit" : used >= limit ? "Limit reached" : ratio >= 0.8 ? "Near limit" : "Within limit";
  return (
    <div className="glass-card stack-sm">
      <div className="section-heading-row">
        <span className="kpi-label">{label}</span>
        <span className="small muted">{state}</span>
      </div>
      <div className="mono">
        {formatNumber(used)} <span className="muted">/ {limitText(limit)}</span>
      </div>
      {limit !== null && (
        <div className="quota-meter" role="progressbar" aria-label={`${label} used`} aria-valuemin={0} aria-valuemax={limit} aria-valuenow={Math.min(used, limit)}>
          <div className={`quota-meter-fill ${ratio >= 1 ? "is-over" : ratio >= 0.8 ? "is-near" : ""}`} style={{ width: `${ratio * 100}%` }} />
        </div>
      )}
    </div>
  );
}

export default function UsagePage() {
  const { org, orgPath } = useWorkspace();
  const usage = useApi<Usage>(orgPath ? `${orgPath}/usage` : null, { days: 30 });
  const billing = useApi<Billing>(orgPath ? `${orgPath}/billing` : null);
  const [change, setChange] = useState<PlanChange | null>(null);
  const { mutate, error: actionError } = useMutation(() => {
    usage.reload();
    billing.reload();
  });

  if (!orgPath || !org) return <NoOrganization />;
  const isOwner = org.role === "owner";
  const u = usage.data;
  const b = billing.data;
  const providerLabel = b?.provider_mode === "local_test" ? "Local test billing - no payment is taken" : `Billing provider: ${b?.provider_mode ?? ""}`;
  const switchPlan = (plan: Plan) => mutate(async () => setChange(await api.post<PlanChange>(`${orgPath}/billing/plan`, { plan_key: plan.key })));
  const series = (field: "traces" | "logs" | "metrics") => (u?.daily ?? []).map((d) => ({ t: d.day, v: d[field] ?? 0 }));

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${org.org_name} / PLAN`.toUpperCase()}
        title="Usage and plan"
        description="What this organization has consumed this month, measured against the limits of its plan."
        icon={<Gauge size={14} aria-hidden="true" />}
      />

      <DataState loading={usage.loading} error={usage.error} onRetry={usage.reload} loadingLabel="LOADING USAGE...">
        {u && (
          <>
            <section className="kpi-grid" aria-label="Plan summary">
              <Kpi label="CURRENT PLAN" value={u.plan.name} meta={u.plan.description} />
              <Kpi label="RETENTION" tone="blue" value={`${u.plan.retention_days} days`} meta="Telemetry older than this is deleted" />
              <Kpi label={`DATA INGESTED ${u.month}`} value={formatBytes(u.current.bytes)} meta={`${formatNumber(u.current.events)} events`} />
              <Kpi
                label="LLM TOKENS THIS MONTH"
                tone="blue"
                value={formatNumber(u.current.llm_input_tokens + u.current.llm_output_tokens)}
                meta={`${formatNumber(u.current.llm_input_tokens)} input · ${formatNumber(u.current.llm_output_tokens)} output`}
              />
            </section>

            <Section title={`Quotas for ${u.month}`}>
              <div className="quota-grid">
                <QuotaMeter label="EVENTS THIS MONTH" used={u.current.events} limit={u.plan.monthly_events} />
                <QuotaMeter label="PROJECTS" used={u.current.projects} limit={u.plan.max_projects} />
                <QuotaMeter label="MEMBERS" used={u.current.members} limit={u.plan.max_members} />
                <QuotaMeter label="AI INVESTIGATIONS" used={u.current.llm_investigations} limit={u.plan.monthly_investigations} />
              </div>
              <p className="muted small">Events are spans, log records and metric points. Deterministic reports are not counted as AI investigations. {u.note}</p>
            </Section>

            {u.daily.length === 0 ? (
              <div className="glass-card muted small">No telemetry was recorded in the last 30 days, so there is no daily volume to chart.</div>
            ) : (
              <LineChart
                title="Daily telemetry volume"
                xAxis="date"
                subtitle="Events accepted per day (UTC), last 30 days"
                series={[
                  { id: "traces", label: "spans", tone: "purple", points: series("traces") },
                  { id: "logs", label: "log records", tone: "blue", points: series("logs") },
                  { id: "metrics", label: "metric points", tone: "success", points: series("metrics") },
                ]}
                format={(v) => formatNumber(Math.round(v))}
              />
            )}

            <Section title="Usage by project this month">
              {u.by_project.length === 0 ? (
                <div className="glass-card muted small">No project has sent telemetry this month.</div>
              ) : (
                <div className="glass-card table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Project</th>
                        <th className="num">Events</th>
                        <th className="num">Share</th>
                      </tr>
                    </thead>
                    <tbody>
                      {u.by_project.map((row) => (
                        <tr key={row.project}>
                          <td>{row.project}</td>
                          <td className="num">{row.events.toLocaleString()}</td>
                          <td className="num">{u.current.events > 0 ? `${((row.events / u.current.events) * 100).toFixed(1)}%` : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Section>
          </>
        )}
      </DataState>

      <Section title="Plans">
        <DataState loading={billing.loading} error={billing.error} onRetry={billing.reload} loadingLabel="LOADING PLANS...">
          {b && (
            <>
              <div className="notice" role="note">
                {b.pricing_note}{" "}
                {b.self_service
                  ? isOwner
                    ? `${providerLabel}.`
                    : `${providerLabel}. Only an organization owner can switch plans.`
                  : "Plans are managed by the operator of this deployment; contact them to change plan."}
                {b.current_period_end && ` Current period ends ${formatDateTime(b.current_period_end)}.`}
              </div>
              {actionError && <ErrorAlert message={actionError} />}
              {change && (
                <div className="alert alert-info" role="status">
                  <span>
                    Plan change {change.status} via {change.provider}
                    {change.reference && ` (reference ${change.reference})`}.{" "}
                    {change.checkout_url && (
                      <a href={change.checkout_url} rel="noreferrer">
                        Continue to checkout
                      </a>
                    )}
                  </span>
                </div>
              )}
              <div className="glass-card table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Plan</th>
                      <th className="num">Projects</th>
                      <th className="num">Members</th>
                      <th className="num">Events / month</th>
                      <th className="num">Retention</th>
                      <th className="num">AI investigations / month</th>
                      <th className="num">Metric series / environment</th>
                      <th className="num">Ingest requests / s</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {b.plans.map((plan) => (
                      <tr key={plan.key}>
                        <td>
                          <strong>{plan.name}</strong>
                          <div className="muted small">{plan.description}</div>
                        </td>
                        <td className="num">{limitText(plan.max_projects)}</td>
                        <td className="num">{limitText(plan.max_members)}</td>
                        <td className="num">{limitText(plan.monthly_events)}</td>
                        <td className="num">{plan.retention_days} days</td>
                        <td className="num">{limitText(plan.monthly_investigations)}</td>
                        <td className="num">{formatNumber(plan.max_series_per_env)}</td>
                        <td className="num">{formatNumber(plan.ingest_requests_per_second)}</td>
                        <td>
                          {plan.key === b.plan_key ? (
                            <span className="badge badge-accent">Current plan ({b.status})</span>
                          ) : b.self_service && isOwner ? (
                            <ConfirmButton
                              label="Switch plan"
                              confirmLabel={`Switch to ${plan.name}`}
                              className="btn btn-secondary btn-compact"
                              message={`Switch ${org.org_name} to the ${plan.name} plan? ${providerLabel}.`}
                              onConfirm={async () => void (await switchPlan(plan))}
                            />
                          ) : (
                            <span className="muted small">Not active</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </DataState>
      </Section>
    </div>
  );
}
