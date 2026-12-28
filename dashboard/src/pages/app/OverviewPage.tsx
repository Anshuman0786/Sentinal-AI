import { AlertTriangle, ArrowRight, Clock, Plug, ShieldCheck, Timer, Zap } from "lucide-react";
import { Link } from "react-router-dom";
import { LineChart, toPoints } from "../../components/LineChart";
import { PixelAlertIcon, PixelChartIcon, PixelNodeIcon } from "../../components/PixelIcons";
import { DataState, EmptyState, Kpi, NoEnvironment, PageHeader, SeverityBadge, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDuration, formatPercent, formatRate, formatRelative, formatTime, KIND_LABELS, signalLabel, signalValue } from "../../lib/format";
import type { Overview } from "../../types";

export default function OverviewPage() {
  const { envPath, env, project, minutes, refreshMs } = useWorkspace();
  const { data, error, loading, refreshing, reload } = useApi<Overview>(envPath ? `${envPath}/overview` : null, { minutes }, refreshMs);

  if (!envPath) return <NoEnvironment />;
  const neverConnected = data !== null && data.ingestion.first_event_at === null;

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Overview"
        description="Service health, traffic and incidents for the selected environment."
        icon={<PixelChartIcon size={14} />}
        actions={<TimeControls onRefresh={reload} refreshing={refreshing} />}
      />

      <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING ENVIRONMENT TELEMETRY...">
        {data && neverConnected && (
          <EmptyState
            title="No telemetry received yet"
            action={
              <Link to="/app/integrations" className="btn btn-primary">
                <Plug size={15} aria-hidden="true" />
                <span>Connect an application</span>
              </Link>
            }
          >
            This environment has not received any traces, metrics or logs. Create an ingestion key and point your OpenTelemetry exporter at SentinelAI.
          </EmptyState>
        )}

        {data && !neverConnected && (
          <>
            <section className="kpi-grid" aria-label="Environment summary">
              <Kpi
                label="ACTIVE INCIDENTS"
                tone={data.incidents.active ? "critical" : "success"}
                value={data.incidents.active}
                meta={`${data.incidents.critical} critical · ${data.incidents.resolved} resolved`}
                icon={<PixelAlertIcon size={15} className="kpi-icon" />}
              />
              <Kpi
                label="SERVICE HEALTH"
                tone="blue"
                value={
                  <>
                    {data.services.healthy}
                    <span className="muted small"> healthy</span>
                  </>
                }
                meta={`${data.services.degraded} degraded · ${data.services.failing} failing · ${data.services.no_data} silent`}
                icon={<PixelNodeIcon size={15} className="kpi-icon kpi-icon--blue" />}
              />
              <Kpi
                label="REQUEST RATE"
                value={formatRate(data.request_rate)}
                meta={`Error rate ${formatPercent(data.error_rate, 2)}`}
                icon={<Zap size={15} className="kpi-icon" />}
              />
              <Kpi
                label="LATENCY P95"
                tone="blue"
                value={formatDuration(data.latency.p95_ms)}
                meta={`p50 ${formatDuration(data.latency.p50_ms)} · p99 ${formatDuration(data.latency.p99_ms)}`}
                icon={<Timer size={15} className="kpi-icon kpi-icon--blue" />}
              />
            </section>

            <div className={`notice ${data.ingestion.connected ? "" : "notice--warn"}`} role="status">
              {data.ingestion.connected ? (
                <>
                  <ShieldCheck size={14} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> Receiving telemetry — last event {formatRelative(data.ingestion.last_event_at)}, analysed up to{" "}
                  {formatTime(data.ingestion.last_processed_bucket)}.
                </>
              ) : (
                <>
                  <AlertTriangle size={14} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> No telemetry in the last 5 minutes (last event {formatRelative(data.ingestion.last_event_at)}). Charts show
                  stored history only. <Link to="/app/integrations">Check the integration</Link>.
                </>
              )}
            </div>

            <div className="charts-grid">
              <LineChart
                title="Request rate"
                subtitle={`Requests per second, ${data.step_seconds}s resolution`}
                series={[{ id: "rate", label: "req/s", tone: "purple", points: toPoints(data.series, "request_rate") }]}
                format={(v) => v.toFixed(v < 10 ? 2 : 0)}
              />
              <LineChart
                title="Error rate"
                subtitle="Share of requests that failed"
                series={[{ id: "errors", label: "errors", tone: "critical", points: toPoints(data.series, "error_rate") }]}
                format={(v) => formatPercent(v)}
              />
              <LineChart
                title="Latency"
                subtitle="Response time percentiles across services"
                series={[
                  { id: "p50", label: "p50", tone: "success", points: toPoints(data.series, "p50_ms") },
                  { id: "p95", label: "p95", tone: "blue", points: toPoints(data.series, "p95_ms") },
                  { id: "p99", label: "p99", tone: "purple", points: toPoints(data.series, "p99_ms") },
                ]}
                format={(v) => formatDuration(v)}
              />
              <LineChart
                title="Incident trend"
                xAxis="date"
                subtitle="Incidents opened per day, last 14 days"
                series={[
                  { id: "total", label: "all", tone: "blue", points: data.incident_trend.map((d) => ({ t: d.day, v: d.total })) },
                  { id: "severe", label: "high + critical", tone: "critical", points: data.incident_trend.map((d) => ({ t: d.day, v: d.severe })) },
                ]}
                format={(v) => v.toFixed(0)}
              />
            </div>

            <section className="stack" aria-label="Recent anomalies">
              <div className="section-heading-row">
                <h2 className="section-heading">Recent anomalies</h2>
                <Link to="/app/anomalies" className="incident-cta">
                  <span>All anomalies</span>
                  <ArrowRight size={14} aria-hidden="true" />
                </Link>
              </div>
              {data.recent_anomalies.length === 0 ? (
                <div className="glass-card muted small">No anomalies detected in this environment.</div>
              ) : (
                <div className="glass-card table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Started</th>
                        <th>Service</th>
                        <th>Signal</th>
                        <th>Type</th>
                        <th>Severity</th>
                        <th className="num">Value</th>
                        <th className="num">Baseline</th>
                        <th>State</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.recent_anomalies.map((a) => (
                        <tr key={a.id}>
                          <td className="mono small">
                            <Clock size={11} aria-hidden="true" /> {formatRelative(a.started_at)}
                          </td>
                          <td>
                            <Link to={`/app/services/${encodeURIComponent(a.service)}`}>{a.service}</Link>
                          </td>
                          <td>{signalLabel(a.signal)}</td>
                          <td className="small">{KIND_LABELS[a.kind] ?? a.kind}</td>
                          <td>
                            <SeverityBadge severity={a.severity} />
                          </td>
                          <td className="num">{signalValue(a.signal, a.value)}</td>
                          <td className="num">{signalValue(a.signal, a.baseline)}</td>
                          <td>
                            {a.incident_id ? <Link to={`/app/incidents/${a.incident_id}`}>{a.status} · incident</Link> : <span className="muted">{a.status}</span>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </DataState>
    </div>
  );
}
