import { useId, useMemo, useState } from "react";
import { ArrowRight, Plug } from "lucide-react";
import { Link } from "react-router-dom";
import { PixelNodeIcon } from "../../components/PixelIcons";
import { EXTERNAL_PREFIX, ServiceLink } from "../../components/telemetry";
import { DataState, HealthBadge, NoEnvironment, PageHeader, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDuration, formatNumber, formatPercent, formatRate } from "../../lib/format";
import type { Health } from "../../types";

interface GraphNode {
  id: string;
  label: string;
  observed: boolean;
  health: Health;
  request_rate: number | null;
  error_rate: number | null;
  p95_ms: number | null;
}

interface GraphEdge {
  source: string;
  target: string;
  observed: boolean;
  calls: number;
  call_rate: number;
  error_rate: number;
  avg_ms: number;
}

interface Placed {
  node: GraphNode;
  x: number;
  y: number;
}

const NODE_W = 176;
const NODE_H = 58;
const COL_GAP = 156;
const ROW_GAP = 30;
const PAD = 24;
const LOOP_DEPTH = 46;
const HEALTH_COLOR: Record<Health, string> = {
  healthy: "var(--status-success)",
  degraded: "var(--sev-medium)",
  failing: "var(--sev-critical)",
  no_data: "var(--text-muted)",
  unknown: "var(--text-muted)",
};
const HEALTH_TEXT: Record<Health, string> = { healthy: "Healthy", degraded: "Degraded", failing: "Failing", no_data: "No data", unknown: "Not observed" };
const LEGEND: Array<{ label: string; color: string; dashed?: boolean; note: string }> = [
  { label: "Healthy", color: HEALTH_COLOR.healthy, note: "no open failure anomalies" },
  { label: "Degraded", color: HEALTH_COLOR.degraded, note: "open low or medium failure anomaly" },
  { label: "Failing", color: HEALTH_COLOR.failing, note: "open high or critical failure anomaly; also marks edges with failed calls" },
  { label: "No data", color: HEALTH_COLOR.no_data, note: "no telemetry for 10 minutes" },
  { label: "Inferred", color: HEALTH_COLOR.unknown, dashed: true, note: "dashed: not instrumented, seen only in its callers' client spans" },
];
const edgeKey = (source: string, target: string) => `${source}\u0000${target}`;
const clip = (text: string, max: number) => (text.length > max ? `${text.slice(0, max - 1)}…` : text);

/**
 * Layered left-to-right layout. A node's layer is its longest path from an entry node.
 * Edges that close a cycle are found with a depth-first search and left out of the
 * layering, so the computation always terminates; they are still drawn.
 */
function layoutGraph(nodes: GraphNode[], edges: GraphEdge[]) {
  const ids = nodes.map((n) => n.id);
  const out = new Map<string, string[]>(ids.map((id) => [id, []]));
  const incoming = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const e of edges) {
    if (e.source === e.target || !out.has(e.source) || !out.has(e.target)) continue;
    out.get(e.source)?.push(e.target);
    incoming.get(e.target)?.push(e.source);
  }

  const state = new Map<string, "open" | "done">();
  const postorder: string[] = [];
  const back = new Set<string>();
  const visit = (id: string) => {
    state.set(id, "open");
    for (const next of out.get(id) ?? []) {
      if (state.get(next) === "open") back.add(edgeKey(id, next));
      else if (!state.has(next)) visit(next);
    }
    state.set(id, "done");
    postorder.push(id);
  };
  const entries = ids.filter((id) => (incoming.get(id) ?? []).length === 0);
  for (const id of [...entries, ...ids]) if (!state.has(id)) visit(id);

  const layer = new Map<string, number>(ids.map((id) => [id, 0]));
  for (const id of [...postorder].reverse()) {
    for (const next of out.get(id) ?? []) {
      if (!back.has(edgeKey(id, next))) layer.set(next, Math.max(layer.get(next) ?? 0, (layer.get(id) ?? 0) + 1));
    }
  }

  const columns: GraphNode[][] = [];
  for (const node of nodes) (columns[layer.get(node.id) ?? 0] ??= []).push(node);
  const row = new Map<string, number>();
  for (const column of columns) {
    if (!column) continue;
    // Order each column by the average row of its callers to reduce edge crossings.
    const weight = (n: GraphNode) => {
      const rows = (incoming.get(n.id) ?? []).map((id) => row.get(id)).filter((r): r is number => r !== undefined);
      return rows.length ? rows.reduce((a, b) => a + b, 0) / rows.length : Number.MAX_SAFE_INTEGER;
    };
    const weights = new Map(column.map((n) => [n.id, weight(n)]));
    column.sort((a, b) => (weights.get(a.id) ?? 0) - (weights.get(b.id) ?? 0) || a.label.localeCompare(b.label));
    column.forEach((n, index) => row.set(n.id, index));
  }

  const tallest = Math.max(1, ...columns.map((c) => c?.length ?? 0));
  const innerHeight = tallest * NODE_H + (tallest - 1) * ROW_GAP;
  const placed = new Map<string, Placed>();
  columns.forEach((column, index) => {
    if (!column) return;
    const offset = (innerHeight - (column.length * NODE_H + (column.length - 1) * ROW_GAP)) / 2;
    column.forEach((node, r) => placed.set(node.id, { node, x: PAD + index * (NODE_W + COL_GAP), y: PAD + offset + r * (NODE_H + ROW_GAP) }));
  });
  const hasLoop = edges.some((e) => e.source !== e.target && (layer.get(e.target) ?? 0) <= (layer.get(e.source) ?? 0));
  return {
    placed,
    width: PAD * 2 + columns.length * NODE_W + Math.max(0, columns.length - 1) * COL_GAP,
    height: PAD * 2 + innerHeight + (hasLoop ? LOOP_DEPTH : 0),
  };
}

/** Path and label anchor for an edge. Forward edges are S-curves; edges going backwards loop underneath. */
function edgePath(from: Placed, to: Placed) {
  if (to.x > from.x) {
    const sx = from.x + NODE_W;
    const sy = from.y + NODE_H / 2;
    const tx = to.x - 3;
    const ty = to.y + NODE_H / 2;
    const bend = (tx - sx) / 2;
    return { d: `M${sx} ${sy} C${sx + bend} ${sy} ${tx - bend} ${ty} ${tx} ${ty}`, lx: (sx + tx) / 2, ly: (sy + ty) / 2 };
  }
  const sx = from.x + NODE_W / 2;
  const sy = from.y + NODE_H;
  const tx = to.x + NODE_W / 2 + (to.x === from.x ? 24 : 0);
  const ty = to.y + NODE_H + 3;
  const cy = Math.max(sy, ty) + LOOP_DEPTH;
  const side = to.x === from.x ? NODE_W : 0;
  return { d: `M${sx} ${sy} C${sx + side} ${cy} ${tx + side} ${cy} ${tx} ${ty}`, lx: (sx + tx) / 2 + (side * 3) / 4, ly: (sy + 6 * cy + ty) / 8 };
}

function NodePanel({ node, edges, labels }: { node: GraphNode; edges: GraphEdge[]; labels: Map<string, string> }) {
  const upstream = edges.filter((e) => e.target === node.id);
  const downstream = edges.filter((e) => e.source === node.id);
  const list = (items: GraphEdge[], pick: (e: GraphEdge) => string, empty: string) =>
    items.length === 0 ? (
      <p className="muted small">{empty}</p>
    ) : (
      <ul className="map-panel-list">
        {items.map((e) => (
          <li key={edgeKey(e.source, e.target)}>
            <span className="mono small">{labels.get(pick(e)) ?? pick(e)}</span>
            <span className="muted small">
              {formatRate(e.call_rate)} · {formatPercent(e.error_rate)} errors{e.observed ? "" : " · inferred"}
            </span>
          </li>
        ))}
      </ul>
    );
  const hasPage = node.observed && !node.id.startsWith(EXTERNAL_PREFIX);
  return (
    <>
      <div className="section-heading-row">
        <h2 className="chart-title">{node.label}</h2>
        <HealthBadge health={node.health} />
      </div>
      {!node.observed && <p className="muted small">Inferred dependency: this node does not send telemetry itself. It appears because instrumented services call it.</p>}
      <dl className="key-value">
        <dt>Request rate</dt>
        <dd>{formatRate(node.request_rate)}</dd>
        <dt>Error rate</dt>
        <dd>{formatPercent(node.error_rate, 2)}</dd>
        <dt>Latency p95</dt>
        <dd>{formatDuration(node.p95_ms)}</dd>
      </dl>
      <h3 className="evidence-section-label">UPSTREAM · CALLERS</h3>
      {list(upstream, (e) => e.source, "Nothing was observed calling this node.")}
      <h3 className="evidence-section-label">DOWNSTREAM · CALLS</h3>
      {list(downstream, (e) => e.target, "No outgoing calls were observed.")}
      {hasPage && (
        <Link to={`/app/services/${encodeURIComponent(node.id)}`} className="incident-cta">
          <span>Open service page</span>
          <ArrowRight size={14} aria-hidden="true" />
        </Link>
      )}
    </>
  );
}

export default function ServiceMapPage() {
  const { envPath, env, project, minutes, refreshMs } = useWorkspace();
  const { data, error, loading, refreshing, reload } = useApi<{ nodes: GraphNode[]; edges: GraphEdge[] }>(envPath ? `${envPath}/graph` : null, { minutes }, refreshMs);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const markerId = useId().replace(/:/g, "");
  const model = useMemo(() => (data ? layoutGraph(data.nodes, data.edges) : null), [data]);

  if (!envPath) return <NoEnvironment />;
  const nodes = data?.nodes ?? [];
  const edges = data?.edges ?? [];
  const labels = new Map(nodes.map((n) => [n.id, n.label]));
  const selected = nodes.find((n) => n.id === selectedId) ?? null;
  // Only instrumented services have a detail page to link to.
  const observedIds = new Set(nodes.filter((n) => n.observed).map((n) => n.id));
  const nodeCell = (id: string) => (observedIds.has(id) ? <ServiceLink name={id} /> : <span className="mono">{labels.get(id) ?? id}</span>);

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Service map"
        description="Dependencies observed between services in the selected time range, built from trace spans."
        icon={<PixelNodeIcon size={14} />}
        actions={<TimeControls onRefresh={reload} refreshing={refreshing} />}
      />

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING DEPENDENCY GRAPH..."
        empty={data !== null && nodes.length === 0}
        emptyTitle="No services to map yet"
        emptyBody="The map is built from trace spans. Send traces from at least one instrumented service to see it here."
        emptyAction={
          <Link to="/app/integrations" className="btn btn-primary">
            <Plug size={15} aria-hidden="true" />
            <span>Connect an application</span>
          </Link>
        }
      >
        {model && (
          <>
            {edges.length === 0 && (
              <div className="notice" role="status">
                No calls between services were observed in the selected time range, so the nodes below are not connected. Widen the range, or check that trace context is propagated between services.
              </div>
            )}

            <div className="two-col">
              <div className="glass-card stack">
                <ul className="map-legend" aria-label="Legend">
                  {LEGEND.map((item) => (
                    <li key={item.label} title={item.note}>
                      <span className={`map-swatch ${item.dashed ? "map-swatch--dashed" : ""}`} style={{ borderColor: item.color, background: item.dashed ? "transparent" : item.color }} aria-hidden="true" />
                      <span>
                        {item.label} <span className="muted">— {item.note}</span>
                      </span>
                    </li>
                  ))}
                </ul>
                <div className="map-scroll">
                  <svg width={model.width} height={model.height} viewBox={`0 0 ${model.width} ${model.height}`} className="service-map" role="group" aria-label="Service dependency graph. Each node is a button; the same data is listed in the table below.">
                    <defs>
                      {(["ok", "error"] as const).map((kind) => (
                        <marker key={kind} id={`${markerId}-${kind}`} markerUnits="userSpaceOnUse" markerWidth={10} markerHeight={10} refX={8} refY={5} orient="auto">
                          <path d="M0 0 L10 5 L0 10 Z" fill={kind === "error" ? "var(--sev-critical)" : "var(--text-muted)"} />
                        </marker>
                      ))}
                    </defs>
                    {edges.map((e) => {
                      const from = model.placed.get(e.source);
                      const to = model.placed.get(e.target);
                      if (!from || !to || e.source === e.target) return null;
                      const { d, lx, ly } = edgePath(from, to);
                      const failing = e.error_rate > 0;
                      const text = `${formatRate(e.call_rate)} · ${formatPercent(e.error_rate)} err`;
                      const width = text.length * 5.9 + 10;
                      const dimmed = selectedId !== null && e.source !== selectedId && e.target !== selectedId;
                      return (
                        <g key={edgeKey(e.source, e.target)} className={`map-edge ${failing ? "is-error" : ""} ${dimmed ? "is-dimmed" : ""}`}>
                          <path d={d} strokeDasharray={e.observed ? undefined : "6 5"} markerEnd={`url(#${markerId}-${failing ? "error" : "ok"})`} />
                          <rect x={lx - width / 2} y={ly - 9} width={width} height={17} rx={3} />
                          <text x={lx} y={ly + 3} textAnchor="middle">
                            {text}
                          </text>
                          <title>{`${labels.get(e.source)} calls ${labels.get(e.target)}: ${text}${e.observed ? "" : " (inferred)"}`}</title>
                        </g>
                      );
                    })}
                    {[...model.placed.values()].map(({ node, x, y }) => {
                      const color = HEALTH_COLOR[node.health] ?? HEALTH_COLOR.unknown;
                      const meta = node.observed ? `${HEALTH_TEXT[node.health] ?? node.health}${node.request_rate !== null ? ` · ${formatRate(node.request_rate)}` : ""}` : "Not observed";
                      return (
                        <g
                          key={node.id}
                          transform={`translate(${x} ${y})`}
                          className={`map-node ${selectedId === node.id ? "is-selected" : ""}`}
                          tabIndex={0}
                          role="button"
                          aria-pressed={selectedId === node.id}
                          aria-label={`${node.label}: ${HEALTH_TEXT[node.health] ?? node.health}${node.observed ? "" : ", inferred"}. Show details.`}
                          onClick={() => setSelectedId(node.id)}
                          onFocus={() => setSelectedId(node.id)}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              setSelectedId(node.id);
                            }
                          }}
                        >
                          <rect className="map-node-box" width={NODE_W} height={NODE_H} rx={4} stroke={color} strokeDasharray={node.observed ? undefined : "5 4"} />
                          {node.observed && <rect width={6} height={NODE_H} fill={color} shapeRendering="crispEdges" />}
                          <rect x={NODE_W - 14} y={8} width={6} height={6} fill={node.observed ? color : "none"} stroke={color} shapeRendering="crispEdges" />
                          <text className="map-node-label" x={16} y={24}>
                            {clip(node.label, 20)}
                          </text>
                          <text className="map-node-meta" x={16} y={43}>
                            {meta}
                          </text>
                          {!node.observed && (
                            <text className="map-node-tag" x={NODE_W - 8} y={43} textAnchor="end">
                              INFERRED
                            </text>
                          )}
                          <title>{node.label}</title>
                        </g>
                      );
                    })}
                  </svg>
                </div>
              </div>

              <aside className="glass-card stack" aria-label="Selected node" aria-live="polite">
                {selected ? (
                  <NodePanel node={selected} edges={edges} labels={labels} />
                ) : (
                  <>
                    <h2 className="chart-title">Node details</h2>
                    <p className="muted small">Select a node in the map, by click or with Tab and Enter, to see its metrics and the services it talks to.</p>
                  </>
                )}
              </aside>
            </div>

            <section className="stack" aria-label="Dependencies as a table">
              <h2 className="section-heading">Dependencies</h2>
              {edges.length === 0 ? (
                <div className="glass-card muted small">No calls between services in the selected time range.</div>
              ) : (
                <div className="glass-card table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Caller</th>
                        <th>Callee</th>
                        <th className="num">Call rate</th>
                        <th className="num">Calls</th>
                        <th className="num">Error rate</th>
                        <th className="num">Avg duration</th>
                        <th>Source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {edges.map((e) => (
                        <tr key={edgeKey(e.source, e.target)}>
                          <td>{nodeCell(e.source)}</td>
                          <td>{nodeCell(e.target)}</td>
                          <td className="num">{formatRate(e.call_rate)}</td>
                          <td className="num">{formatNumber(e.calls)}</td>
                          <td className="num">{formatPercent(e.error_rate, 2)}</td>
                          <td className="num">{formatDuration(e.avg_ms)}</td>
                          <td>
                            <span className={`badge ${e.observed ? "badge-accent" : "badge-neutral"}`}>{e.observed ? "Observed" : "Inferred"}</span>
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
