import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, Plug } from "lucide-react";
import { Link } from "react-router-dom";
import { PixelNodeIcon } from "../../components/PixelIcons";
import { DataState, HealthBadge, Kpi, NoEnvironment, PageHeader, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDuration, formatPercent, formatRate, formatRelative } from "../../lib/format";
import type { Health, ServiceRow } from "../../types";

type SortKey = "name" | "health" | "request_rate" | "error_rate" | "p50_ms" | "p95_ms" | "p99_ms" | "open_anomalies" | "last_seen_at";
const HEALTH_RANK: Record<Health, number> = { failing: 0, degraded: 1, no_data: 2, unknown: 3, healthy: 4 };
const COLUMNS: Array<{ key: SortKey; label: string; num?: boolean }> = [
  { key: "name", label: "Service" },
  { key: "health", label: "Health" },
  { key: "request_rate", label: "Request rate", num: true },
  { key: "error_rate", label: "Error rate", num: true },
  { key: "p50_ms", label: "p50", num: true },
  { key: "p95_ms", label: "p95", num: true },
  { key: "p99_ms", label: "p99", num: true },
  { key: "open_anomalies", label: "Open anomalies", num: true },
  { key: "last_seen_at", label: "Last seen" },
];

function sortValue(row: ServiceRow, key: SortKey): number | string | null {
  if (key === "health") return HEALTH_RANK[row.health] ?? 9;
  if (key === "last_seen_at") return new Date(row.last_seen_at).getTime();
  return row[key];
}

export default function ServicesPage() {
  const { envPath, env, project, minutes, refreshMs } = useWorkspace();
  const { data, error, loading, refreshing, reload } = useApi<{ items: ServiceRow[] }>(envPath ? `${envPath}/services` : null, { minutes }, refreshMs);
  const [query, setQuery] = useState("");
  const [health, setHealth] = useState("");
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "health", dir: 1 });

  const rows = useMemo(() => {
    const text = query.trim().toLowerCase();
    const filtered = (data?.items ?? []).filter((s) => (!text || s.name.toLowerCase().includes(text)) && (!health || s.health === health));
    return filtered.sort((a, b) => {
      const av = sortValue(a, sort.key);
      const bv = sortValue(b, sort.key);
      if (av === bv) return a.name.localeCompare(b.name);
      // Services without a measurement always sort last.
      if (av === null) return 1;
      if (bv === null) return -1;
      return (typeof av === "string" && typeof bv === "string" ? av.localeCompare(bv) : av < bv ? -1 : 1) * sort.dir;
    });
  }, [data, query, health, sort]);

  if (!envPath) return <NoEnvironment />;
  const all = data?.items ?? [];
  const count = (h: Health) => all.filter((s) => s.health === h).length;
  const toggleSort = (key: SortKey) => setSort((s) => (s.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: key === "name" || key === "health" ? 1 : -1 }));

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Services"
        description="Health, traffic and latency for every service that has reported telemetry in this environment."
        icon={<PixelNodeIcon size={14} />}
        actions={<TimeControls onRefresh={reload} refreshing={refreshing} />}
      />

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING SERVICES..."
        empty={data !== null && all.length === 0}
        emptyTitle="No services discovered yet"
        emptyBody="Services appear here once they send traces, metrics or logs with a service.name resource attribute."
        emptyAction={
          <Link to="/app/integrations" className="btn btn-primary">
            <Plug size={15} aria-hidden="true" />
            <span>Connect an application</span>
          </Link>
        }
      >
        <section className="kpi-grid" aria-label="Service health summary">
          <Kpi label="HEALTHY" tone="success" value={count("healthy")} meta={`of ${all.length} services`} />
          <Kpi label="DEGRADED" tone="blue" value={count("degraded")} meta="Open low or medium failure anomaly" />
          <Kpi label="FAILING" tone="critical" value={count("failing")} meta="Open high or critical failure anomaly" />
          <Kpi label="SILENT" value={count("no_data")} meta="No telemetry for 10 minutes" />
        </section>

        <div className="filters" role="search">
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter by name" aria-label="Filter services by name" />
          <select value={health} onChange={(e) => setHealth(e.target.value)} aria-label="Filter by health">
            <option value="">Any health</option>
            <option value="healthy">Healthy</option>
            <option value="degraded">Degraded</option>
            <option value="failing">Failing</option>
            <option value="no_data">No data</option>
          </select>
          <span className="muted small filters-count" aria-live="polite">
            {rows.length} of {all.length} shown
          </span>
        </div>

        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                {COLUMNS.map((col) => {
                  const active = sort.key === col.key;
                  return (
                    <th key={col.key} className={col.num ? "num" : undefined} aria-sort={active ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
                      <button type="button" className={`th-sort ${active ? "is-active" : ""}`} onClick={() => toggleSort(col.key)}>
                        <span>{col.label}</span>
                        {active && (sort.dir === 1 ? <ArrowUp size={11} aria-hidden="true" /> : <ArrowDown size={11} aria-hidden="true" />)}
                      </button>
                    </th>
                  );
                })}
                <th>Version</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td colSpan={COLUMNS.length + 1} className="muted small">
                    No services match the current filters. Clear the name or health filter to see all {all.length}.
                  </td>
                </tr>
              )}
              {rows.map((s) => (
                <tr key={s.name}>
                  <td>
                    <Link to={`/app/services/${encodeURIComponent(s.name)}`}>{s.name}</Link>
                  </td>
                  <td>
                    <HealthBadge health={s.health} />
                  </td>
                  <td className="num">{s.requests ? formatRate(s.request_rate) : "—"}</td>
                  <td className="num">{formatPercent(s.error_rate, 2)}</td>
                  <td className="num">{formatDuration(s.p50_ms)}</td>
                  <td className="num">{formatDuration(s.p95_ms)}</td>
                  <td className="num">{formatDuration(s.p99_ms)}</td>
                  <td className="num">{s.open_anomalies ? <Link to={`/app/anomalies?status=open&kind=failure&service=${encodeURIComponent(s.name)}`}>{s.open_anomalies}</Link> : 0}</td>
                  <td className="mono small">{formatRelative(s.last_seen_at)}</td>
                  <td className="mono small">{s.version ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </DataState>
    </div>
  );
}
