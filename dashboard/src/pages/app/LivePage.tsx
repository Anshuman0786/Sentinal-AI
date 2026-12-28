import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Pause, Play, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../../api/http";
import { PixelLoader } from "../../components/PixelLoader";
import { PixelTerminalIcon } from "../../components/PixelIcons";
import { LogSeverityBadge, ServiceSelect } from "../../components/telemetry";
import { ErrorAlert, Kpi, NoEnvironment, PageHeader } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { formatDuration, formatTime } from "../../lib/format";

interface LiveLog {
  id: string;
  ts: string;
  service: string;
  severity: string;
  body: string;
  trace_id: string | null;
}

interface LiveSpan {
  trace_id: string;
  span_id: string;
  ts: string;
  service: string;
  name: string;
  duration_ms: number;
  is_error: boolean;
  http_status: number | null;
}

interface LiveResponse {
  now: string;
  since: string;
  counts: { spans: number; logs: number; metric_points: number };
  logs: LiveLog[];
  spans: LiveSpan[];
}

const POLL_MS = 3000;
const MAX_ROWS = 200;

/** Put the newest batch first, drop rows already shown, keep at most MAX_ROWS. */
function prepend<T>(incoming: T[], current: T[], id: (row: T) => string): T[] {
  if (incoming.length === 0) return current;
  const seen = new Set(current.map(id));
  return [...incoming.filter((row) => !seen.has(id(row))), ...current].slice(0, MAX_ROWS);
}

export default function LivePage() {
  const { envPath, env, project } = useWorkspace();
  const [logs, setLogs] = useState<LiveLog[]>([]);
  const [spans, setSpans] = useState<LiveSpan[]>([]);
  const [last, setLast] = useState<Pick<LiveResponse, "now" | "since" | "counts"> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [service, setService] = useState("");
  const [attempt, setAttempt] = useState(0);
  const sinceRef = useRef<string | null>(null);

  // A different environment starts a new stream.
  useEffect(() => {
    sinceRef.current = null;
    setLogs([]);
    setSpans([]);
    setLast(null);
    setError(null);
  }, [envPath]);

  useEffect(() => {
    if (!envPath || paused) return;
    let cancelled = false;
    let inFlight = false;
    let timer = 0;
    let controller: AbortController | null = null;

    const poll = async () => {
      timer = 0;
      // One request at a time, and none while the tab is in the background.
      if (cancelled || inFlight || document.visibilityState !== "visible") return;
      inFlight = true;
      controller = new AbortController();
      try {
        const res = await api.get<LiveResponse>(`${envPath}/live`, { since: sinceRef.current, limit: MAX_ROWS }, controller.signal);
        if (cancelled) return;
        sinceRef.current = res.now;
        setLogs((current) => prepend(res.logs, current, (row) => row.id));
        setSpans((current) => prepend(res.spans, current, (row) => row.span_id));
        setLast({ now: res.now, since: res.since, counts: res.counts });
        setError(null);
      } catch (err) {
        if (!cancelled) setError(errorMessage(err, "Failed to load live telemetry"));
      } finally {
        inFlight = false;
        if (!cancelled) timer = window.setTimeout(poll, POLL_MS);
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible" && !timer && !inFlight) void poll();
    };

    void poll();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller?.abort();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [envPath, paused, attempt]);

  if (!envPath) return <NoEnvironment />;

  const clear = () => {
    setLogs([]);
    setSpans([]);
  };
  const shownLogs = service ? logs.filter((row) => row.service === service) : logs;
  const shownSpans = service ? spans.filter((row) => row.service === service) : spans;
  const windowLabel = last ? `${formatTime(last.since)} to ${formatTime(last.now)}` : "Waiting for the first poll";
  const emptyHint = paused ? "The stream is paused. Resume to receive new rows." : service ? `Nothing from ${service} yet. New rows appear as they arrive.` : "Nothing received yet. New rows appear as they arrive.";

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Live tail"
        description="Requests and logs as they arrive. Polls every 3 seconds while this tab is visible and keeps the latest 200 rows of each."
        icon={<PixelTerminalIcon size={14} />}
        actions={
          <div className="filters">
            <ServiceSelect value={service} onChange={setService} />
            <button type="button" className={`btn btn-compact ${paused ? "btn-primary" : "btn-secondary"}`} onClick={() => setPaused((p) => !p)} aria-pressed={paused}>
              {paused ? <Play size={13} aria-hidden="true" /> : <Pause size={13} aria-hidden="true" />}
              <span>{paused ? "Resume" : "Pause"}</span>
            </button>
            <button type="button" className="btn btn-secondary btn-compact" onClick={clear} disabled={logs.length === 0 && spans.length === 0}>
              <Trash2 size={13} aria-hidden="true" />
              <span>Clear</span>
            </button>
          </div>
        }
      />

      {error && <ErrorAlert message={`${error} Retrying every 3 seconds.`} onRetry={() => setAttempt((n) => n + 1)} />}

      {last === null && !error && !paused ? (
        <PixelLoader label="CONNECTING TO LIVE TELEMETRY..." />
      ) : (
        <>
          <div className={`notice ${paused ? "notice--warn" : ""}`} role="status">
            <span className="live-state">{paused ? "PAUSED" : "LIVE"}</span> {paused ? "Polling is stopped; rows below are not updating." : `Last poll window: ${windowLabel}.`}
          </div>

          <section className="kpi-grid live-kpis" aria-label="Telemetry received in the last poll window">
            <Kpi label="SPANS RECEIVED" value={last ? last.counts.spans.toLocaleString() : "—"} meta={windowLabel} />
            <Kpi label="LOGS RECEIVED" tone="blue" value={last ? last.counts.logs.toLocaleString() : "—"} meta={windowLabel} />
            <Kpi label="METRIC POINTS RECEIVED" tone="success" value={last ? last.counts.metric_points.toLocaleString() : "—"} meta={windowLabel} />
          </section>

          <div className="grid-2">
            <section className="stack" aria-label="Live requests">
              <div className="section-heading-row">
                <h2 className="section-heading">Requests</h2>
                <span className="count-pill mono">{shownSpans.length}</span>
              </div>
              <div className="glass-card table-wrap live-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Service</th>
                      <th>Operation</th>
                      <th className="num">Duration</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shownSpans.length === 0 && (
                      <tr>
                        <td colSpan={5} className="muted small">
                          {emptyHint}
                        </td>
                      </tr>
                    )}
                    {shownSpans.map((row) => (
                      <tr key={row.span_id}>
                        <td className="mono small">{formatTime(row.ts)}</td>
                        <td className="mono small">{row.service}</td>
                        <td>
                          <Link to={`/app/traces/${row.trace_id}`} className="mono small">
                            {row.name}
                          </Link>
                        </td>
                        <td className="num">{formatDuration(row.duration_ms)}</td>
                        <td>
                          {row.is_error ? (
                            <span className="badge sev-critical">
                              <AlertTriangle size={10} aria-hidden="true" /> Error{row.http_status ? ` ${row.http_status}` : ""}
                            </span>
                          ) : (
                            <span className="badge badge-neutral">{row.http_status ?? "OK"}</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="stack" aria-label="Live logs">
              <div className="section-heading-row">
                <h2 className="section-heading">Logs</h2>
                <span className="count-pill mono">{shownLogs.length}</span>
              </div>
              <div className="glass-card table-wrap live-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Severity</th>
                      <th>Service</th>
                      <th>Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shownLogs.length === 0 && (
                      <tr>
                        <td colSpan={4} className="muted small">
                          {emptyHint}
                        </td>
                      </tr>
                    )}
                    {shownLogs.map((row) => (
                      <tr key={row.id}>
                        <td className="mono small">{formatTime(row.ts)}</td>
                        <td>
                          <LogSeverityBadge severity={row.severity} />
                        </td>
                        <td className="mono small">{row.service}</td>
                        <td className="log-body">
                          {row.body}
                          {row.trace_id && (
                            <>
                              {" "}
                              <Link to={`/app/traces/${row.trace_id}`}>trace</Link>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
