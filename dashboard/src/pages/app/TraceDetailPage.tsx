import { useMemo, useState } from "react";
import { AlertTriangle, ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { PixelNodeIcon } from "../../components/PixelIcons";
import { JsonBlock, LogSeverityBadge, ServiceLink } from "../../components/telemetry";
import { CopyButton, DataState, Kpi, NoEnvironment, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime, formatDuration, formatTime } from "../../lib/format";

interface Span {
  span_id: string;
  parent_span_id: string | null;
  service: string;
  name: string;
  kind: number;
  start_time: string;
  offset_ms: number;
  duration_ms: number;
  is_error: boolean;
  status_message: string | null;
  http_status: number | null;
  attributes: Record<string, unknown> | null;
  events: Array<{ name: string; attributes?: Record<string, unknown> }>;
}

interface TraceDetail {
  trace_id: string;
  start_time: string;
  duration_ms: number;
  services: string[];
  spans: Span[];
  logs: Array<{ id: string; ts: string; service: string; severity: string; body: string; span_id: string | null }>;
}

// OpenTelemetry span kinds.
const KIND_LABEL: Record<number, string> = { 1: "Internal", 2: "Server", 3: "Client", 4: "Producer", 5: "Consumer" };
const SERVICE_COLORS = ["var(--accent-primary)", "var(--accent-secondary)", "var(--status-success)", "var(--sev-medium)", "var(--sev-high)"];

/** Depth-first order of the span tree. Spans whose parent is not in the trace are treated as roots. */
function flatten(spans: Span[]): Array<{ span: Span; depth: number }> {
  const ids = new Set(spans.map((s) => s.span_id));
  const children = new Map<string, Span[]>();
  const roots: Span[] = [];
  for (const span of spans) {
    if (span.parent_span_id && span.parent_span_id !== span.span_id && ids.has(span.parent_span_id)) {
      const siblings = children.get(span.parent_span_id) ?? [];
      siblings.push(span);
      children.set(span.parent_span_id, siblings);
    } else {
      roots.push(span);
    }
  }
  const rows: Array<{ span: Span; depth: number }> = [];
  const seen = new Set<string>();
  const walk = (span: Span, depth: number) => {
    if (seen.has(span.span_id)) return;
    seen.add(span.span_id);
    rows.push({ span, depth });
    for (const child of children.get(span.span_id) ?? []) walk(child, depth + 1);
  };
  roots.forEach((root) => walk(root, 0));
  // Spans caught in a parent cycle are unreachable from any root; list them rather than hide them.
  spans.forEach((span) => walk(span, 0));
  return rows;
}

function SpanPanel({ span }: { span: Span }) {
  return (
    <section className="glass-card stack" aria-label="Selected span" aria-live="polite">
      <div className="section-heading-row">
        <h2 className="chart-title">{span.name}</h2>
        {span.is_error ? (
          <span className="badge sev-critical">
            <AlertTriangle size={10} aria-hidden="true" /> Error
          </span>
        ) : (
          <span className="badge health-healthy">OK</span>
        )}
      </div>
      <dl className="key-value">
        <dt>Service</dt>
        <dd>
          <ServiceLink name={span.service} />
        </dd>
        <dt>Kind</dt>
        <dd>{KIND_LABEL[span.kind] ?? `Kind ${span.kind}`}</dd>
        <dt>Started</dt>
        <dd>
          {formatDateTime(span.start_time)} (+{formatDuration(span.offset_ms)})
        </dd>
        <dt>Duration</dt>
        <dd>{formatDuration(span.duration_ms)}</dd>
        <dt>HTTP status</dt>
        <dd>{span.http_status ?? "—"}</dd>
        <dt>Status message</dt>
        <dd>{span.status_message || "—"}</dd>
        <dt>Span ID</dt>
        <dd>{span.span_id}</dd>
        <dt>Parent span</dt>
        <dd>{span.parent_span_id ?? "None (root span)"}</dd>
      </dl>
      <h3 className="evidence-section-label">ATTRIBUTES</h3>
      <JsonBlock value={span.attributes} emptyLabel="This span has no attributes." />
      <h3 className="evidence-section-label">EVENTS</h3>
      {span.events.length === 0 ? (
        <p className="muted small">No events or exceptions were recorded on this span.</p>
      ) : (
        span.events.map((event, index) => (
          <div key={index} className="stack-sm">
            <span className={`badge ${event.name === "exception" ? "sev-critical" : "badge-neutral"}`}>{event.name}</span>
            <JsonBlock value={event.attributes} emptyLabel="This event has no attributes." />
          </div>
        ))
      )}
    </section>
  );
}

export default function TraceDetailPage() {
  const { traceId = "" } = useParams();
  const { envPath, env, project } = useWorkspace();
  const { data, error, loading, reload } = useApi<TraceDetail>(envPath ? `${envPath}/traces/${encodeURIComponent(traceId)}` : null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const rows = useMemo(() => (data ? flatten(data.spans) : []), [data]);

  if (!envPath) return <NoEnvironment />;
  const total = data && data.duration_ms > 0 ? data.duration_ms : 1;
  const color = (service: string) => SERVICE_COLORS[(data?.services.indexOf(service) ?? 0) % SERVICE_COLORS.length];
  const selected = data?.spans.find((s) => s.span_id === selectedId) ?? null;
  const errors = data?.spans.filter((s) => s.is_error).length ?? 0;

  return (
    <div className="stack-lg">
      <div className="detail-nav-row">
        <Link to="/app/traces" className="back-link">
          <ArrowLeft size={14} aria-hidden="true" />
          <span>All traces</span>
        </Link>
        <Link to={`/app/logs?trace_id=${encodeURIComponent(traceId)}`} className="btn btn-secondary btn-compact">
          Search logs for this trace
        </Link>
      </div>

      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""} / TRACE`.toUpperCase()}
        title={data ? `${rows[0]?.span.service ?? ""} · ${rows[0]?.span.name ?? "Trace"}` : "Trace"}
        description={data ? `Started ${formatDateTime(data.start_time)}` : undefined}
        icon={<PixelNodeIcon size={14} />}
      />

      <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING TRACE...">
        {data && (
          <>
            <div className="glass-card stack">
              <div className="inline-actions">
                <span className="evidence-section-label">TRACE ID</span>
                <span className="mono small trace-id">{data.trace_id}</span>
                <CopyButton value={data.trace_id} label="Copy trace ID" />
              </div>
              <ul className="service-chips chip-list" aria-label="Services in this trace">
                {data.services.map((service) => (
                  <li key={service} className="service-chip">
                    <span className="wf-swatch" style={{ background: color(service) }} aria-hidden="true" />
                    <ServiceLink name={service} />
                  </li>
                ))}
              </ul>
            </div>

            <section className="kpi-grid" aria-label="Trace summary">
              <Kpi label="DURATION" value={formatDuration(data.duration_ms)} />
              <Kpi label="SPANS" tone="blue" value={data.spans.length} meta={data.spans.length >= 1000 ? "Showing the first 1,000 spans" : undefined} />
              <Kpi label="SERVICES" tone="blue" value={data.services.length} />
              <Kpi label="ERROR SPANS" tone={errors ? "critical" : "success"} value={errors} />
            </section>

            <section className="stack" aria-label="Span waterfall">
              <h2 className="section-heading">Waterfall</h2>
              <p className="muted small">Bars show when each span ran relative to the whole trace. Select a span to see its attributes and events.</p>
              <div className="glass-card waterfall-wrap">
                <ol className="waterfall">
                  {rows.map(({ span, depth }) => {
                    const left = Math.min(99.5, Math.max(0, (span.offset_ms / total) * 100));
                    const width = Math.min(100 - left, Math.max(0.5, (span.duration_ms / total) * 100));
                    return (
                      <li key={span.span_id}>
                        <button
                          type="button"
                          className={`wf-row ${selectedId === span.span_id ? "is-selected" : ""}`}
                          aria-pressed={selectedId === span.span_id}
                          onClick={() => setSelectedId(selectedId === span.span_id ? null : span.span_id)}
                        >
                          <span className="wf-label" style={{ paddingLeft: `${Math.min(depth, 12) * 0.9}rem` }}>
                            {span.is_error && <AlertTriangle size={12} className="wf-error-icon" aria-label="Error" />}
                            <span className="wf-service">{span.service}</span>
                            <span className="wf-name">{span.name}</span>
                          </span>
                          <span className="wf-track" aria-hidden="true">
                            <span className="wf-bar" style={{ left: `${left}%`, width: `${width}%`, background: span.is_error ? "var(--sev-critical)" : color(span.service) }} />
                          </span>
                          <span className="wf-duration mono small">{formatDuration(span.duration_ms)}</span>
                        </button>
                      </li>
                    );
                  })}
                </ol>
              </div>
            </section>

            {selected ? <SpanPanel span={selected} /> : <div className="glass-card muted small">No span selected. Select a row in the waterfall to inspect it.</div>}

            <section className="stack" aria-label="Correlated logs">
              <h2 className="section-heading">Logs in this trace</h2>
              {data.logs.length === 0 ? (
                <div className="glass-card muted small">No log records carry this trace ID. Logs are linked when the logging SDK attaches the active trace context.</div>
              ) : (
                <div className="glass-card table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Severity</th>
                        <th>Service</th>
                        <th>Message</th>
                        <th>Span</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.logs.map((log) => (
                        <tr key={log.id}>
                          <td className="mono small cell-nowrap">{formatTime(log.ts)}</td>
                          <td>
                            <LogSeverityBadge severity={log.severity} />
                          </td>
                          <td className="mono small">{log.service}</td>
                          <td className="log-body">{log.body}</td>
                          <td>
                            {log.span_id && data.spans.some((s) => s.span_id === log.span_id) ? (
                              <button type="button" className="link-button small" onClick={() => setSelectedId(log.span_id)}>
                                Show span
                              </button>
                            ) : (
                              <span className="muted small">—</span>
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
