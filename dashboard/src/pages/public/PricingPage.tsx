import { Link } from "react-router-dom";
import { DataState } from "../../components/ui";
import { useAuth } from "../../context/AuthContext";
import { useApi } from "../../hooks/useApi";
import { formatNumber } from "../../lib/format";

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

const limit = (value: number | null) => (value === null ? "Unlimited" : formatNumber(value, 0));

export default function PricingPage() {
  const { user } = useAuth();
  const { data, error, loading, reload } = useApi<{ plans: Plan[]; pricing_note: string }>("/public/plans");
  const rows: Array<[string, (p: Plan) => string]> = [
    ["Projects", (p) => limit(p.max_projects)],
    ["Team members", (p) => limit(p.max_members)],
    ["Telemetry events per month", (p) => limit(p.monthly_events)],
    ["Raw telemetry retention", (p) => `${p.retention_days} days`],
    ["LLM investigations per month", (p) => limit(p.monthly_investigations)],
    ["Metric series per environment", (p) => formatNumber(p.max_series_per_env, 0)],
    ["Ingestion requests per second (per key)", (p) => formatNumber(p.ingest_requests_per_second, 0)],
  ];

  return (
    <div className="landing">
      <section>
        <h1 className="landing-heading">Plans</h1>
        <p className="landing-lede">Plans differ by limits, not by features. Detection, correlation, root-cause ranking and rule-based reports are included in every plan.</p>
      </section>
      <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING PLANS...">
        {data && (
          <>
            <div className="notice">{data.pricing_note}</div>
            <div className="grid-3">
              {data.plans.map((plan) => (
                <article key={plan.key} className="glass-card feature-card stack-sm">
                  <span className="rank-pill rank-pill--primary">{plan.name.toUpperCase()}</span>
                  <p>{plan.description}</p>
                  <dl className="key-value">
                    {rows.map(([label, get]) => (
                      <span key={label} style={{ display: "contents" }}>
                        <dt>{label}</dt>
                        <dd>{get(plan)}</dd>
                      </span>
                    ))}
                  </dl>
                </article>
              ))}
            </div>
            <div className="landing-cta">
              <Link to={user ? "/app/usage" : "/register"} className="btn btn-primary">
                {user ? "See your usage and plan" : "Start on the Free plan"}
              </Link>
            </div>
          </>
        )}
      </DataState>
    </div>
  );
}
