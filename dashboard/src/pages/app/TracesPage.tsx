import { useEffect, useState } from "react";
import { AlertTriangle, Check } from "lucide-react";
import { Link } from "react-router-dom";
import { PixelNodeIcon } from "../../components/PixelIcons";
import { ServiceSelect, useCursorList, useUrlFilters, type TraceRow } from "../../components/telemetry";
import { DataState, ErrorAlert, NoEnvironment, PageHeader, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { formatDateTime, formatDuration } from "../../lib/format";

export default function TracesPage() {
  const { envPath, env, project, minutes, refreshMs } = useWorkspace();
  const filters = useUrlFilters();
  const service = filters.get("service");
  const errorsOnly = filters.get("errors") === "1";
  const sort = filters.get("sort") === "slowest" ? "slowest" : "recent";
  const parsedMin = Number(filters.get("min_ms"));
  const minMs = Number.isFinite(parsedMin) && parsedMin > 0 ? parsedMin : 0;

  const [draftMin, setDraftMin] = useState(minMs ? String(minMs) : "");
  useEffect(() => setDraftMin(minMs ? String(minMs) : ""), [minMs]);

  const list = useCursorList<TraceRow>(
    envPath ? `${envPath}/traces` : null,
    { minutes, service, errors_only: errorsOnly, min_duration_ms: minMs, sort, limit: 50 },
    refreshMs
  );

  if (!envPath) return <NoEnvironment />;
  const items = list.items ?? [];
  const filtered = Boolean(service || errorsOnly || minMs);
  const applyMin = () => {
    const value = Number(draftMin);
    filters.set({ min_ms: Number.isFinite(value) && value > 0 ? String(value) : "" });
  };

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Traces"
        description={service ? `Requests handled by ${service} in the selected time range.` : "Requests entering the system in the selected time range. Pick a service to see the requests it handled."}
        icon={<PixelNodeIcon size={14} />}
        actions={<TimeControls onRefresh={list.reload} refreshing={list.refreshing} />}
      />

      <form
        className="filters"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          applyMin();
        }}
      >
        <ServiceSelect value={service} onChange={(value) => filters.set({ service: value })} />
        <select value={sort} onChange={(e) => filters.set({ sort: e.target.value === "slowest" ? "slowest" : "" })} aria-label="Sort order">
          <option value="recent">Most recent first</option>
          <option value="slowest">Slowest first</option>
        </select>
        <input
          type="number"
          min={0}
          step="any"
          inputMode="decimal"
          value={draftMin}
          onChange={(e) => setDraftMin(e.target.value)}
          onBlur={applyMin}
          placeholder="Min duration (ms)"
          aria-label="Minimum duration in milliseconds"
          className="filter-number"
        />
        <label className="checkbox-row">
          <input type="checkbox" checked={errorsOnly} onChange={(e) => filters.set({ errors: e.target.checked ? "1" : "" })} />
          <span>Errors only</span>
        </label>
        {filtered && (
          <button type="button" className="btn btn-secondary btn-compact" onClick={() => filters.set({ service: "", errors: "", min_ms: "" })}>
            Clear filters
          </button>
        )}
      </form>

      <DataState
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        loadingLabel="LOADING TRACES..."
        empty={list.items !== null && items.length === 0}
        emptyTitle={filtered ? "No traces match these filters" : "No traces in this time range"}
        emptyBody={
          filtered
            ? "Widen the time range, lower the minimum duration or clear the filters."
            : "No request spans were received in the selected time range. Widen the range, or check that your services export traces over OTLP."
        }
      >
        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Started</th>
                <th>Service</th>
                <th>Operation</th>
                <th className="num">Duration</th>
                <th className="num">Spans</th>
                <th className="num">Services</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {items.map((row, index) => (
                <tr key={`${row.trace_id}-${index}`}>
                  <td className="mono small cell-nowrap">{formatDateTime(row.start_time)}</td>
                  <td className="mono small">{row.root_service}</td>
                  <td>
                    <Link to={`/app/traces/${row.trace_id}`} className="mono small" title={`Open trace ${row.trace_id}`}>
                      {row.root_name}
                    </Link>
                  </td>
                  <td className="num">{formatDuration(row.duration_ms)}</td>
                  <td className="num">{row.span_count}</td>
                  <td className="num">{row.service_count}</td>
                  <td>
                    {row.has_error ? (
                      <span className="badge sev-critical">
                        <AlertTriangle size={10} aria-hidden="true" /> Error{row.http_status ? ` ${row.http_status}` : ""}
                      </span>
                    ) : (
                      <span className="badge health-healthy">
                        <Check size={10} aria-hidden="true" /> OK{row.http_status ? ` ${row.http_status}` : ""}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="load-more">
          {list.moreError && <ErrorAlert message={list.moreError} onRetry={list.loadMore} />}
          <span className="muted small" aria-live="polite">
            {items.length.toLocaleString()} traces loaded{list.paused ? " · auto-refresh paused while older traces are shown" : ""}
          </span>
          {sort === "slowest" ? (
            <span className="muted small">Slowest-first shows the top 50 only. Switch to most recent first to page through all traces.</span>
          ) : list.hasMore ? (
            <button type="button" className="btn btn-secondary" onClick={list.loadMore} disabled={list.loadingMore}>
              {list.loadingMore ? "Loading..." : "Load more"}
            </button>
          ) : (
            <span className="muted small">End of results for this time range.</span>
          )}
        </div>
      </DataState>
    </div>
  );
}
