import { useMemo, useRef, useState } from "react";

export interface ChartSeries {
  id: string;
  label: string;
  /** `purple`, `blue`, `critical`, `success` or `warning` map to design tokens. */
  tone?: "purple" | "blue" | "critical" | "success" | "warning";
  points: Array<{ t: string; v: number | null }>;
}

interface Props {
  title: string;
  subtitle?: string;
  series: ChartSeries[];
  format?: (value: number) => string;
  height?: number;
  /** `date` for series with one point per day; default labels the axis with times of day. */
  xAxis?: "time" | "date";
  /** Vertical markers, for example deployments or incident starts. */
  markers?: Array<{ t: string; label: string }>;
}

const TONE_VAR: Record<string, string> = {
  purple: "var(--accent-primary)",
  blue: "var(--accent-secondary)",
  critical: "var(--sev-critical)",
  success: "var(--status-success)",
  warning: "var(--sev-medium)",
};
const TONE_ORDER = ["purple", "blue", "success", "warning", "critical"] as const;
const W = 720;
const PAD = { top: 12, right: 12, bottom: 22, left: 52 };

/**
 * Stepped ("pixel") time-series chart. Renders only the values it is given:
 * gaps in the data are drawn as gaps, not interpolated.
 */
export function LineChart({ title, subtitle, series, format = (v) => v.toFixed(2), height = 190, markers = [], xAxis = "time" }: Props) {
  const axisLabel = (t: number) =>
    xAxis === "date" ? new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : new Date(t).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  const pointLabel = (t: number) => (xAxis === "date" ? new Date(t).toLocaleDateString(undefined, { dateStyle: "medium" }) : new Date(t).toLocaleTimeString(undefined, { hour12: false }));
  const svgRef = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);

  const model = useMemo(() => {
    const times = Array.from(new Set(series.flatMap((s) => s.points.map((p) => new Date(p.t).getTime())))).sort((a, b) => a - b);
    const values = series.flatMap((s) => s.points.map((p) => p.v).filter((v): v is number => v !== null));
    const max = values.length ? Math.max(...values) : 1;
    const min = values.length ? Math.min(0, ...values) : 0;
    const span = max - min || 1;
    const t0 = times[0] ?? 0;
    const t1 = times[times.length - 1] ?? 1;
    const x = (t: number) => PAD.left + ((t - t0) / (t1 - t0 || 1)) * (W - PAD.left - PAD.right);
    const y = (v: number) => PAD.top + (1 - (v - min) / (span * 1.08)) * (height - PAD.top - PAD.bottom);
    return { times, min, max, x, y, t0, t1 };
  }, [series, height]);

  const paths = useMemo(
    () =>
      series.map((s, index) => {
        let d = "";
        let pen = false;
        for (const p of s.points) {
          if (p.v === null) {
            pen = false;
            continue;
          }
          const px = model.x(new Date(p.t).getTime()).toFixed(1);
          const py = model.y(p.v).toFixed(1);
          d += pen ? ` H${px} V${py}` : ` M${px} ${py}`;
          pen = true;
        }
        return { id: s.id, d, color: TONE_VAR[s.tone ?? TONE_ORDER[index % TONE_ORDER.length]] };
      }),
    [series, model]
  );

  const hasData = model.times.length > 0 && paths.some((p) => p.d);
  const hoverTime = hover !== null ? model.times[hover] : null;

  const onMove = (clientX: number) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || !model.times.length) return;
    const ratio = (clientX - rect.left) / rect.width;
    const target = model.t0 + ((ratio * W - PAD.left) / (W - PAD.left - PAD.right)) * (model.t1 - model.t0);
    let best = 0;
    for (let i = 1; i < model.times.length; i += 1) {
      if (Math.abs(model.times[i] - target) < Math.abs(model.times[best] - target)) best = i;
    }
    setHover(best);
  };

  const ticks = [model.max, (model.max + model.min) / 2, model.min];
  return (
    <section className="glass-card chart-card" aria-label={title}>
      <div className="chart-header">
        <div className="chart-title-group">
          <div>
            <h2 className="chart-title">{title}</h2>
            {subtitle && <p className="chart-subtitle">{subtitle}</p>}
          </div>
        </div>
        <div className="chart-legend">
          {series.map((s, index) => (
            <span className="legend-item" key={s.id}>
              <span className="legend-swatch" style={{ background: TONE_VAR[s.tone ?? TONE_ORDER[index % TONE_ORDER.length]] }} />
              {s.label}
            </span>
          ))}
        </div>
      </div>

      {hasData ? (
        <svg
          ref={svgRef}
          viewBox={`0 0 ${W} ${height}`}
          className="line-chart"
          role="img"
          aria-label={`${title} chart`}
          onMouseMove={(e) => onMove(e.clientX)}
          onMouseLeave={() => setHover(null)}
          onTouchMove={(e) => onMove(e.touches[0].clientX)}
        >
          {ticks.map((tick, i) => (
            <g key={i}>
              <line x1={PAD.left} x2={W - PAD.right} y1={model.y(tick)} y2={model.y(tick)} className="line-chart-grid" />
              <text x={PAD.left - 6} y={model.y(tick) + 3} className="line-chart-tick" textAnchor="end">
                {format(tick)}
              </text>
            </g>
          ))}
          <text x={PAD.left} y={height - 5} className="line-chart-tick">
            {axisLabel(model.t0)}
          </text>
          <text x={W - PAD.right} y={height - 5} className="line-chart-tick" textAnchor="end">
            {axisLabel(model.t1)}
          </text>
          {markers.map((m, i) => {
            const t = new Date(m.t).getTime();
            if (t < model.t0 || t > model.t1) return null;
            return (
              <g key={i}>
                <line x1={model.x(t)} x2={model.x(t)} y1={PAD.top} y2={height - PAD.bottom} className="line-chart-marker" />
                <title>{m.label}</title>
              </g>
            );
          })}
          {paths.map((p) => (
            <path key={p.id} d={p.d} fill="none" stroke={p.color} strokeWidth={2} shapeRendering="crispEdges" />
          ))}
          {hoverTime !== null && <line x1={model.x(hoverTime)} x2={model.x(hoverTime)} y1={PAD.top} y2={height - PAD.bottom} className="line-chart-cursor" />}
        </svg>
      ) : (
        <div className="chart-empty muted small">No data in the selected time range.</div>
      )}

      <div className="chart-tooltip-bar" aria-live="polite">
        {hoverTime !== null ? (
          <>
            <span className="tooltip-tag">{pointLabel(hoverTime)}</span>
            <span className="tooltip-detail">
              {series
                .map((s) => {
                  const point = s.points.find((p) => new Date(p.t).getTime() === hoverTime);
                  return `${s.label}: ${point && point.v !== null ? format(point.v) : "no data"}`;
                })
                .join("  ·  ")}
            </span>
          </>
        ) : (
          <span className="tooltip-hint">Hover the chart to read values</span>
        )}
      </div>
    </section>
  );
}

/** Convert API series rows (`{t, field}`) into chart points. */
export function toPoints(rows: Array<Record<string, unknown>>, field: string): Array<{ t: string; v: number | null }> {
  return rows.map((row) => ({ t: String(row.t), v: typeof row[field] === "number" ? (row[field] as number) : null }));
}
