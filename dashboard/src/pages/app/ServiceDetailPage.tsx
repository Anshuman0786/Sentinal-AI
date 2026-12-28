import { ArrowLeft, FileText, GitBranch, Timer, Zap } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { LineChart, toPoints } from "../../components/LineChart";
import { PixelAlertIcon, PixelNodeIcon } from "../../components/PixelIcons";
import { ServiceLink } from "../../components/telemetry";
import { DataState, HealthBadge, Kpi, NoEnvironment, PageHeader, SeverityBadge, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { DETECTOR_LABELS, formatDuration, formatPercent, formatRate, formatRelative, KIND_LABELS, signalLabel, signalValue } from "../../lib/format";
import type { Anomaly, SeriesPoint, ServiceRow } from "../../types";

interface ServiceDetail extends ServiceRow {
  upstream: string[];
  downstream: string[];
  step_seconds: number;
  series: SeriesPoint[];
  anomalies: Anomaly[];
}

function DependencyList({ title, empty, names }: { title: string; empty: string; names: string[] }) {
  return (
    <div className="glass-card stack">
      <h2 className="evidence-section-label">{title}</h2>
      {names.length === 0 ? (
        <p className="muted small">{empty}</p>
      ) : (
        <ul className="service-chips chip-list">
          {names.map((name) => (
            <li key={name}>
              <ServiceLink name={name} chip />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function ServiceDetailPage() {
  const { name = "" } = useParams();
  const { envPath, env, project, minutes, refreshMs } = useWorkspace();
  const { data, error, loading, refreshing, reload } = useApi<ServiceDetail>(envPath ? `${envPath}/services/${encodeURIComponent(name)}` : null, { minutes }, refreshMs);

  if (!envPath) return <NoEnvironment />;
  const query = `service=${encodeURIComponent(name)}`;

  return (
    <div className="stack-lg">
      <div className="detail-nav-row">
        <Link to="/app/services" className="back-link">
          <ArrowLeft size={14} aria-hidden="true" />
          <span>All services</span>
        </Link>
        <div className="inline-actions">
          <Link to={`/app/logs?${query}`} className="btn btn-secondary btn-compact">
            <FileText size={13} aria-hidden="true" />
            <span>Logs</span>
          </Link>
          <Link to={`/app/traces?${query}`} className="btn btn-secondary btn-compact">
            <GitBranch size={13} aria-hidden="true" />
            <span>Traces</span>
          </Link>
          <Link to="/app/map" className="btn btn-secondary btn-compact">
            <PixelNodeIcon size={13} />
            <span>Service map</span>
          </Link>
        </div>
      </div>

      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""} / SERVICE`.toUpperCase()}
        title={name}
        description={data ? `Version ${data.version ?? "not reported"} · first seen ${formatRelative(data.first_seen_at)} · last seen ${formatRelative(data.last_seen_at)}` : undefined}
        icon={<PixelNodeIcon size={14} />}
        actions={<TimeControls onRefresh={reload} refreshing={refreshing} />}
      />

      <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING SERVICE...">
        {data && (
          <>
            <section className="kpi-grid" aria-label="Service summary">
              <Kpi
                label="HEALTH"
                tone={data.health === "healthy" ? "success" : data.health === "failing" ? "critical" : "blue"}
                value={<HealthBadge health={data.health} />}
                meta={`${data.open_anomalies} open failure ${data.open_anomalies === 1 ? "anomaly" : "anomalies"}`}
                icon={<PixelAlertIcon size={15} className="kpi-icon" />}
              />
              <Kpi label="REQUEST RATE" value={data.requests ? formatRate(data.request_rate) : "—"} meta={`${data.requests.toLocaleString()} requests in range`} icon={<Zap size={15} className="kpi-icon" />} />
              <Kpi label="ERROR RATE" tone={data.error_rate ? "critical" : "success"} value={formatPercent(data.error_rate, 2)} meta="Share of requests that failed" />
              <Kpi
                label="LATENCY P95"
                tone="blue"
                value={formatDuration(data.p95_ms)}
                meta={`p50 ${formatDuration(data.p50_ms)} · p99 ${formatDuration(data.p99_ms)}`}
                icon={<Timer size={15} className="kpi-icon kpi-icon--blue" />}
              />
            </section>

            {data.requests === 0 && (
              <div className="notice notice--warn" role="status">
                No requests were recorded for this service in the selected time range. Widen the range, or check that the service is still exporting telemetry.
              </div>
            )}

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
                subtitle="Response time percentiles"
                series={[
                  { id: "p50", label: "p50", tone: "success", points: toPoints(data.series, "p50_ms") },
                  { id: "p95", label: "p95", tone: "blue", points: toPoints(data.series, "p95_ms") },
                  { id: "p99", label: "p99", tone: "purple", points: toPoints(data.series, "p99_ms") },
                ]}
                format={(v) => formatDuration(v)}
              />
              <LineChart
                title="Error logs"
                subtitle="Log records at ERROR or above, per second"
                series={[{ id: "logs", label: "logs/s", tone: "warning", points: toPoints(data.series, "log_error_rate") }]}
                format={(v) => v.toFixed(v < 10 ? 2 : 0)}
              />
            </div>

            <section className="grid-2" aria-label="Dependencies">
              <DependencyList title="UPSTREAM · CALLS THIS SERVICE" empty="No callers observed in the selected time range." names={data.upstream} />
              <DependencyList title="DOWNSTREAM · CALLED BY THIS SERVICE" empty="No outgoing calls observed in the selected time range." names={data.downstream} />
            </section>

            <section className="stack" aria-label="Recent anomalies">
              <div className="section-heading-row">
                <h2 className="section-heading">Recent anomalies</h2>
                <Link to={`/app/anomalies?${query}`} className="incident-cta">
                  <span>All anomalies for this service</span>
                </Link>
              </div>
              {data.anomalies.length === 0 ? (
                <div className="glass-card muted small">No anomalies have been detected for this service.</div>
              ) : (
                <div className="glass-card table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Started</th>
                        <th>Signal</th>
                        <th>Type</th>
                        <th>Detector</th>
                        <th>Severity</th>
                        <th className="num">Value</th>
                        <th className="num">Baseline</th>
                        <th>State</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.anomalies.map((a) => (
                        <tr key={a.id}>
                          <td className="mono small">{formatRelative(a.started_at)}</td>
                          <td>{signalLabel(a.signal)}</td>
                          <td className="small">{KIND_LABELS[a.kind] ?? a.kind}</td>
                          <td className="small">{DETECTOR_LABELS[a.detector] ?? a.detector}</td>
                          <td>
                            <SeverityBadge severity={a.severity} />
                          </td>
                          <td className="num">{signalValue(a.signal, a.value)}</td>
                          <td className="num">{signalValue(a.signal, a.baseline)}</td>
                          <td>
                            {a.incident_id ? (
                              <Link to={`/app/incidents/${a.incident_id}`}>{a.status} · incident</Link>
                            ) : (
                              <span className="muted">{a.suppressed ? `${a.status} · false positive` : a.status}</span>
                            )}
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
