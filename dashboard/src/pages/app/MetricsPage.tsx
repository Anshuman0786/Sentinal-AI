import { useEffect, useState } from "react";
import { Plus, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { LineChart } from "../../components/LineChart";
import { PixelChartIcon } from "../../components/PixelIcons";
import { PixelLoader } from "../../components/PixelLoader";
import { ServiceSelect } from "../../components/telemetry";
import { DataState, ErrorAlert, NoEnvironment, PageHeader, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDuration, formatNumber, formatPercent } from "../../lib/format";

interface MetricName {
  name: string;
  kind: string;
  unit: string;
  services: string[];
  series: number;
}

interface MetricResult {
  name: string;
  unit: string;
  step_seconds: number;
  series: Array<{ service: string; points: Array<{ t: string; v: number }> }>;
}

const MAX_CHARTS = 4;

function formatterFor(unit: string): (value: number) => string {
  if (unit === "ratio") return (v) => formatPercent(v);
  if (unit === "ms") return (v) => formatDuration(v);
  return (v) => formatNumber(v);
}

function MetricPanel({
  index,
  metric,
  names,
  service,
  refreshToken,
  onChange,
  onRemove,
}: {
  index: number;
  metric: string;
  names: MetricName[];
  service: string;
  /** Incremented by the page's "Refresh now" button. */
  refreshToken: number;
  onChange: (name: string) => void;
  onRemove?: () => void;
}) {
  const { envPath, minutes, refreshMs } = useWorkspace();
  const [search, setSearch] = useState("");
  const { data, error, loading, reload } = useApi<MetricResult>(envPath ? `${envPath}/metrics/query` : null, { minutes, name: metric, service }, refreshMs);
  useEffect(() => {
    if (refreshToken) reload();
  }, [refreshToken, reload]);

  const text = search.trim().toLowerCase();
  const matches = names.filter((m) => m.name === metric || !text || m.name.toLowerCase().includes(text));
  const builtin = matches.filter((m) => m.kind === "builtin");
  const custom = matches.filter((m) => m.kind !== "builtin");
  const known = names.some((m) => m.name === metric);
  const option = (m: MetricName) => (
    <option key={m.name} value={m.name}>
      {m.name}
      {m.unit ? ` (${m.unit})` : ""}
    </option>
  );

  return (
    <section className="stack metric-panel" aria-label={`Chart ${index + 1}: ${metric}`}>
      <div className="filters metric-picker">
        <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search metrics" aria-label={`Search metrics for chart ${index + 1}`} />
        <select value={metric} onChange={(e) => onChange(e.target.value)} aria-label={`Metric for chart ${index + 1}`}>
          {!known && <option value={metric}>{metric}</option>}
          {builtin.length > 0 && <optgroup label="Built-in service metrics">{builtin.map(option)}</optgroup>}
          {custom.length > 0 && <optgroup label="Application metrics">{custom.map(option)}</optgroup>}
        </select>
        {onRemove && (
          <button type="button" className="btn btn-secondary btn-compact" onClick={onRemove} aria-label={`Remove chart ${index + 1}`} title="Remove chart">
            <X size={13} aria-hidden="true" />
          </button>
        )}
      </div>
      {text && !matches.some((m) => m.name !== metric) && <p className="muted small">No other metric name contains "{search.trim()}".</p>}

      {loading ? (
        <PixelLoader label="LOADING METRIC..." />
      ) : error ? (
        <ErrorAlert message={error} onRetry={reload} />
      ) : data ? (
        <LineChart
          title={data.name}
          subtitle={`Unit: ${data.unit || "none reported"} · ${data.step_seconds}s resolution · ${data.series.length} ${data.series.length === 1 ? "service" : "services"}${service ? ` · filtered to ${service}` : ""}`}
          series={data.series.map((s) => ({ id: s.service, label: s.service, points: s.points }))}
          format={formatterFor(data.unit)}
        />
      ) : null}
    </section>
  );
}

export default function MetricsPage() {
  const { envPath, env, project } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const names = useApi<{ items: MetricName[] }>(envPath ? `${envPath}/metrics/names` : null);
  const [refreshToken, setRefreshToken] = useState(0);

  if (!envPath) return <NoEnvironment />;
  // The same metric name can be reported with more than one kind or unit; list each name once.
  const items = (names.data?.items ?? []).filter((m, i, all) => all.findIndex((other) => other.name === m.name) === i);
  const refreshAll = () => {
    names.reload();
    setRefreshToken((n) => n + 1);
  };
  const service = params.get("service") ?? "";
  const fromUrl = params.getAll("m").slice(0, MAX_CHARTS);
  // With nothing in the URL, start on the first metric the API lists (built-in service metrics come first).
  const charts = fromUrl.length ? fromUrl : items.slice(0, 1).map((m) => m.name);

  const update = (next: string[], nextService = service) => {
    const query = new URLSearchParams();
    next.forEach((name) => query.append("m", name));
    if (nextService) query.set("service", nextService);
    setParams(query, { replace: true });
  };
  const nextMetric = items.find((m) => !charts.includes(m.name))?.name ?? charts[charts.length - 1];

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Metrics"
        description="Chart built-in service metrics and the application metrics your services export. One line per service."
        icon={<PixelChartIcon size={14} />}
        actions={<TimeControls onRefresh={refreshAll} refreshing={names.refreshing} />}
      />

      <DataState
        loading={names.loading}
        error={names.error}
        onRetry={names.reload}
        loadingLabel="LOADING METRIC NAMES..."
        empty={names.data !== null && items.length === 0}
        emptyTitle="No metrics available"
        emptyBody="No metric names were returned for this environment. Export OpenTelemetry metrics from your services to chart them here."
      >
        <div className="section-heading-row">
          <div className="filters">
            <ServiceSelect value={service} onChange={(value) => update(charts, value)} />
            <span className="muted small filters-count">
              {items.length} metric names · {charts.length} of {MAX_CHARTS} charts
            </span>
          </div>
          <button type="button" className="btn btn-primary btn-compact" disabled={charts.length >= MAX_CHARTS} onClick={() => update([...charts, nextMetric])}>
            <Plus size={13} aria-hidden="true" />
            <span>Add chart</span>
          </button>
        </div>

        <div className={charts.length > 1 ? "charts-grid" : "stack"}>
          {charts.map((metric, index) => (
            <MetricPanel
              key={index}
              index={index}
              metric={metric}
              names={items}
              service={service}
              refreshToken={refreshToken}
              onChange={(name) => update(charts.map((current, i) => (i === index ? name : current)))}
              onRemove={charts.length > 1 ? () => update(charts.filter((_, i) => i !== index)) : undefined}
            />
          ))}
        </div>
      </DataState>
    </div>
  );
}
