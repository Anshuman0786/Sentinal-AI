import { Fragment, useEffect, useState } from "react";
import { Search } from "lucide-react";
import { Link } from "react-router-dom";
import { PixelTerminalIcon } from "../../components/PixelIcons";
import { ExpandButton, JsonBlock, LogSeverityBadge, ServiceSelect, useCursorList, useUrlFilters, type LogRow } from "../../components/telemetry";
import { CopyButton, DataState, ErrorAlert, NoEnvironment, PageHeader, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { formatDateTime } from "../../lib/format";

const SEVERITIES = [
  { value: "0", label: "All severities" },
  { value: "9", label: "INFO and above" },
  { value: "13", label: "WARN and above" },
  { value: "17", label: "ERROR and above" },
  { value: "21", label: "FATAL only" },
];
const TRACE_ID = /^[0-9a-f]{32}$/;

export default function LogsPage() {
  const { envPath, env, project, minutes, refreshMs } = useWorkspace();
  const filters = useUrlFilters();
  const service = filters.get("service");
  const severity = SEVERITIES.some((s) => s.value === filters.get("severity")) ? filters.get("severity") : "0";
  const q = filters.get("q");
  const traceId = filters.get("trace_id").trim().toLowerCase();
  const traceIdValid = traceId === "" || TRACE_ID.test(traceId);

  const [draftQ, setDraftQ] = useState(q);
  const [draftTrace, setDraftTrace] = useState(traceId);
  const [open, setOpen] = useState<Set<string>>(new Set());
  // Keep the text boxes in step with the URL (back/forward, links from other pages).
  useEffect(() => setDraftQ(q), [q]);
  useEffect(() => setDraftTrace(traceId), [traceId]);

  const list = useCursorList<LogRow>(
    envPath && traceIdValid ? `${envPath}/logs` : null,
    { minutes, service, min_severity: Number(severity), q, trace_id: traceId, limit: 100 },
    refreshMs
  );

  if (!envPath) return <NoEnvironment />;
  const items = list.items ?? [];
  const filtered = Boolean(service || q || traceId || severity !== "0");
  const toggle = (id: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Logs"
        description="Search log records in the selected time range. Newest first."
        icon={<PixelTerminalIcon size={14} />}
        actions={<TimeControls onRefresh={list.reload} refreshing={list.refreshing} />}
      />

      <form
        className="filters"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          filters.set({ q: draftQ.trim(), trace_id: draftTrace.trim().toLowerCase() });
        }}
      >
        <ServiceSelect value={service} onChange={(value) => filters.set({ service: value })} />
        <select value={severity} onChange={(e) => filters.set({ severity: e.target.value === "0" ? "" : e.target.value })} aria-label="Minimum severity">
          {SEVERITIES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <input type="search" value={draftQ} onChange={(e) => setDraftQ(e.target.value)} placeholder="Search message text" aria-label="Search message text" maxLength={200} className="filter-grow" />
        <input type="search" value={draftTrace} onChange={(e) => setDraftTrace(e.target.value)} placeholder="Trace ID" aria-label="Trace ID" maxLength={32} className="mono" />
        <button type="submit" className="btn btn-primary btn-compact">
          <Search size={13} aria-hidden="true" />
          <span>Search</span>
        </button>
        {filtered && (
          <button type="button" className="btn btn-secondary btn-compact" onClick={() => filters.set({ service: "", severity: "", q: "", trace_id: "" })}>
            Clear filters
          </button>
        )}
      </form>

      {!traceIdValid ? (
        <ErrorAlert message="A trace ID is 32 lowercase hexadecimal characters. Correct it or clear the field to search." />
      ) : (
        <DataState
          loading={list.loading}
          error={list.error}
          onRetry={list.reload}
          loadingLabel="SEARCHING LOGS..."
          empty={list.items !== null && items.length === 0}
          emptyTitle={filtered ? "No logs match these filters" : "No logs in this time range"}
          emptyBody={
            filtered
              ? "Widen the time range, lower the minimum severity or clear the filters."
              : "No log records were received in the selected time range. Widen the range, or check that your services export logs over OTLP."
          }
        >
          <div className="glass-card table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th aria-label="Details" />
                  <th>Time</th>
                  <th>Severity</th>
                  <th>Service</th>
                  <th>Message</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => (
                  <Fragment key={row.id}>
                    <tr>
                      <td>
                        <ExpandButton open={open.has(row.id)} onToggle={() => toggle(row.id)} label="log details" />
                      </td>
                      <td className="mono small cell-nowrap">{formatDateTime(row.ts)}</td>
                      <td>
                        <LogSeverityBadge severity={row.severity} />
                      </td>
                      <td className="mono small">{row.service}</td>
                      <td className="log-body">{row.body}</td>
                    </tr>
                    {open.has(row.id) && (
                      <tr className="row-detail">
                        <td colSpan={5}>
                          <div className="stack">
                            <dl className="key-value">
                              <dt>Timestamp</dt>
                              <dd>{row.ts}</dd>
                              <dt>Severity number</dt>
                              <dd>{row.severity_number}</dd>
                              <dt>Trace</dt>
                              <dd>
                                {row.trace_id ? (
                                  <span className="inline-actions">
                                    <Link to={`/app/traces/${row.trace_id}`}>{row.trace_id}</Link>
                                    <CopyButton value={row.trace_id} label="Copy trace ID" />
                                  </span>
                                ) : (
                                  "Not linked to a trace"
                                )}
                              </dd>
                              <dt>Span</dt>
                              <dd>{row.span_id ?? "—"}</dd>
                            </dl>
                            <JsonBlock value={row.attributes} emptyLabel="This log record has no attributes." />
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>

          <div className="load-more">
            {list.moreError && <ErrorAlert message={list.moreError} onRetry={list.loadMore} />}
            <span className="muted small" aria-live="polite">
              {items.length.toLocaleString()} log records loaded{list.paused ? " · auto-refresh paused while older records are shown" : ""}
            </span>
            {list.hasMore ? (
              <button type="button" className="btn btn-secondary" onClick={list.loadMore} disabled={list.loadingMore}>
                {list.loadingMore ? "Loading..." : "Load more"}
              </button>
            ) : (
              <span className="muted small">End of results for this time range.</span>
            )}
          </div>
        </DataState>
      )}
    </div>
  );
}
