import { useMemo, useState } from "react";
import type { Candidate, IncidentSummary } from "../types";
import { PixelChartIcon } from "./PixelIcons";

interface TooltipState {
  label: string;
  detail: string;
}

const SEVERITIES: Array<{ key: IncidentSummary["severity"]; label: string }> = [
  { key: "critical", label: "CRIT" },
  { key: "high", label: "HIGH" },
  { key: "medium", label: "MED" },
  { key: "low", label: "LOW" },
];

/**
 * Pixel-styled charts computed strictly from the incidents passed in (the current list view).
 * Uses electric purple (total / active) and cyber blue (resolved / service impact) series.
 */
export function IncidentTelemetryCharts({
  incidents,
}: {
  incidents: IncidentSummary[];
}) {
  const [sevTooltip, setSevTooltip] = useState<TooltipState | null>(null);
  const [svcTooltip, setSvcTooltip] = useState<TooltipState | null>(null);

  const severitySeries = useMemo(() => {
    return SEVERITIES.map((s) => {
      const matching = incidents.filter((inc) => inc.severity === s.key);
      const resolved = matching.filter((inc) => inc.status === "resolved").length;
      return {
        ...s,
        total: matching.length,
        active: matching.length - resolved,
        resolved,
      };
    });
  }, [incidents]);

  const maxSevCount = useMemo(
    () => Math.max(1, ...severitySeries.map((d) => d.total)),
    [severitySeries]
  );

  const serviceSeries = useMemo(() => {
    const counts = new Map<string, { total: number; active: number }>();
    for (const inc of incidents) {
      for (const svc of inc.affected_services) {
        const prev = counts.get(svc) || { total: 0, active: 0 };
        counts.set(svc, {
          total: prev.total + 1,
          active: prev.active + (inc.status !== "resolved" ? 1 : 0),
        });
      }
    }
    return [...counts.entries()]
      .map(([service, stats]) => ({ service, ...stats }))
      .sort((a, b) => b.total - a.total || a.service.localeCompare(b.service));
  }, [incidents]);

  const maxSvcCount = useMemo(
    () => Math.max(1, ...serviceSeries.map((s) => s.total)),
    [serviceSeries]
  );

  const BLOCK_STEPS = 8;

  return (
    <div className="charts-grid">
      {/* Chart 1: Severity Breakdown (Active vs Resolved) */}
      <section className="glass-card chart-card" aria-label="Incidents by severity chart">
        <div className="chart-header">
          <div className="chart-title-group">
            <PixelChartIcon size={16} className="chart-icon" />
            <div>
              <h2 className="chart-title">Severity Telemetry</h2>
              <p className="chart-subtitle">Active vs. resolved incident distribution</p>
            </div>
          </div>

          <div className="chart-legend" aria-label="Chart legend">
            <span className="legend-item">
              <span className="legend-swatch legend-swatch--purple" />
              Active
            </span>
            <span className="legend-item">
              <span className="legend-swatch legend-swatch--blue" />
              Resolved
            </span>
          </div>
        </div>

        <div className="pixel-bar-chart" role="img" aria-label="Pixel bar chart of incidents by severity">
          {/* Y-axis pixel grid lines */}
          <div className="pixel-chart-grid" aria-hidden="true">
            <span className="pixel-grid-line">
              <span className="pixel-grid-tick">{maxSevCount}</span>
            </span>
            <span className="pixel-grid-line">
              <span className="pixel-grid-tick">
                {Math.max(1, Math.round(maxSevCount / 2))}
              </span>
            </span>
            <span className="pixel-grid-line">
              <span className="pixel-grid-tick">0</span>
            </span>
          </div>

          <div className="pixel-bars-row">
            {severitySeries.map((item) => {
              const activeBlocks = Math.round((item.active / maxSevCount) * BLOCK_STEPS);
              const resolvedBlocks = Math.round((item.resolved / maxSevCount) * BLOCK_STEPS);
              const tip: TooltipState = {
                label: `${item.label} SEVERITY`,
                detail: `${item.total} total (${item.active} active, ${item.resolved} resolved)`,
              };

              return (
                <button
                  key={item.key}
                  type="button"
                  className="pixel-bar-col"
                  onMouseEnter={() => setSevTooltip(tip)}
                  onMouseLeave={() => setSevTooltip(null)}
                  onFocus={() => setSevTooltip(tip)}
                  onBlur={() => setSevTooltip(null)}
                  aria-label={`${tip.label}: ${tip.detail}`}
                >
                  <div className="pixel-bar-pair">
                    <div className="pixel-bar-stack" title={`${item.active} active`}>
                      {Array.from({ length: BLOCK_STEPS }).map((_, idx) => {
                        const blockNum = BLOCK_STEPS - idx;
                        const filled = item.active > 0 && blockNum <= Math.max(1, activeBlocks);
                        return (
                          <span
                            key={idx}
                            className={`pixel-cell ${filled ? "pixel-cell--purple" : ""}`}
                          />
                        );
                      })}
                    </div>
                    <div className="pixel-bar-stack" title={`${item.resolved} resolved`}>
                      {Array.from({ length: BLOCK_STEPS }).map((_, idx) => {
                        const blockNum = BLOCK_STEPS - idx;
                        const filled =
                          item.resolved > 0 && blockNum <= Math.max(1, resolvedBlocks);
                        return (
                          <span
                            key={idx}
                            className={`pixel-cell ${filled ? "pixel-cell--blue" : ""}`}
                          />
                        );
                      })}
                    </div>
                  </div>
                  <span className="pixel-bar-label">{item.label}</span>
                  <span className="pixel-bar-count">{item.total}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="chart-tooltip-bar" aria-live="polite">
          {sevTooltip ? (
            <>
              <span className="tooltip-tag">{sevTooltip.label}</span>
              <span className="tooltip-detail">{sevTooltip.detail}</span>
            </>
          ) : (
            <span className="tooltip-hint">Hover or focus a severity column for breakdown</span>
          )}
        </div>
      </section>

      {/* Chart 2: Affected Services Impact */}
      <section className="glass-card chart-card" aria-label="Affected services impact chart">
        <div className="chart-header">
          <div className="chart-title-group">
            <PixelChartIcon size={16} className="chart-icon chart-icon--blue" />
            <div>
              <h2 className="chart-title">Service Exposure</h2>
              <p className="chart-subtitle">Incidents impacting each microservice</p>
            </div>
          </div>

          <div className="chart-legend" aria-label="Chart legend">
            <span className="legend-item">
              <span className="legend-swatch legend-swatch--purple" />
              Active
            </span>
            <span className="legend-item">
              <span className="legend-swatch legend-swatch--blue" />
              Total
            </span>
          </div>
        </div>

        {serviceSeries.length === 0 ? (
          <div className="chart-empty muted small">No affected services reported.</div>
        ) : (
          <div className="pixel-hbar-list">
            {serviceSeries.map((svc) => {
              const totalPct = Math.round((svc.total / maxSvcCount) * 100);
              const activePct = Math.round((svc.active / maxSvcCount) * 100);
              const tip: TooltipState = {
                label: svc.service,
                detail: `${svc.total} incident${svc.total === 1 ? "" : "s"} (${svc.active} active)`,
              };

              return (
                <button
                  key={svc.service}
                  type="button"
                  className="pixel-hbar-row"
                  onMouseEnter={() => setSvcTooltip(tip)}
                  onMouseLeave={() => setSvcTooltip(null)}
                  onFocus={() => setSvcTooltip(tip)}
                  onBlur={() => setSvcTooltip(null)}
                  aria-label={`${tip.label}: ${tip.detail}`}
                >
                  <span className="pixel-hbar-name mono">{svc.service}</span>
                  <span className="pixel-hbar-track" aria-hidden="true">
                    <span
                      className="pixel-hbar-fill pixel-hbar-fill--blue"
                      style={{ width: `${totalPct}%` }}
                    />
                    {svc.active > 0 && (
                      <span
                        className="pixel-hbar-fill pixel-hbar-fill--purple"
                        style={{ width: `${activePct}%` }}
                      />
                    )}
                    <span className="pixel-hbar-segments" />
                  </span>
                  <span className="pixel-hbar-val mono">{svc.total}</span>
                </button>
              );
            })}
          </div>
        )}

        <div className="chart-tooltip-bar" aria-live="polite">
          {svcTooltip ? (
            <>
              <span className="tooltip-tag">{svcTooltip.label}</span>
              <span className="tooltip-detail">{svcTooltip.detail}</span>
            </>
          ) : (
            <span className="tooltip-hint">Hover or focus a service row to inspect exposure</span>
          )}
        </div>
      </section>
    </div>
  );
}

/**
 * Pixel-styled comparison of root-cause ranking scores.
 * Scores order candidates by supporting evidence; they are not probabilities,
 * so the bars are labelled with the raw score instead of a percentage.
 */
export function RankingScoreChart({ candidates }: { candidates: Candidate[] }) {
  const [hovered, setHovered] = useState<TooltipState | null>(null);

  if (candidates.length === 0) return null;

  return (
    <div className="glass-card chart-card chart-card--compact">
      <div className="chart-header">
        <div className="chart-title-group">
          <PixelChartIcon size={16} className="chart-icon" />
          <div>
            <h3 className="chart-title">Candidate ranking</h3>
            <p className="chart-subtitle">Ranking score per candidate service (0 to 1, not a probability)</p>
          </div>
        </div>
        <div className="chart-legend">
          <span className="legend-item">
            <span className="legend-swatch legend-swatch--purple" />
            Leading candidate
          </span>
          <span className="legend-item">
            <span className="legend-swatch legend-swatch--blue" />
            Alternatives
          </span>
        </div>
      </div>

      <div className="rca-chart-list">
        {candidates.map((c) => {
          const isPrimary = c.rank === 1;
          const used = Object.values(c.factors).filter((f) => f.available).length;
          const tip: TooltipState = {
            label: `RANK #${c.rank} · ${c.service}`,
            detail: `score ${c.score.toFixed(2)} from ${used} evidence factors (${c.category}${c.is_symptom ? ", likely a downstream symptom" : ""})`,
          };
          return (
            <button
              key={c.id}
              type="button"
              className="rca-chart-row"
              onMouseEnter={() => setHovered(tip)}
              onMouseLeave={() => setHovered(null)}
              onFocus={() => setHovered(tip)}
              onBlur={() => setHovered(null)}
              aria-label={`${tip.label}: ${tip.detail}`}
            >
              <span className="rca-chart-label">
                <span className={`rank-pill ${isPrimary ? "rank-pill--primary" : ""}`}>#{c.rank}</span>
                <span className="mono small">{c.service}</span>
              </span>
              <span className="pixel-hbar-track pixel-hbar-track--tall" aria-hidden="true">
                <span className={`pixel-hbar-fill ${isPrimary ? "pixel-hbar-fill--purple" : "pixel-hbar-fill--blue"}`} style={{ width: `${Math.round(c.score * 100)}%` }} />
                <span className="pixel-hbar-segments" />
              </span>
              <span className="rca-chart-pct mono">{c.score.toFixed(2)}</span>
            </button>
          );
        })}
      </div>

      <div className="chart-tooltip-bar" aria-live="polite">
        {hovered ? (
          <>
            <span className="tooltip-tag">{hovered.label}</span>
            <span className="tooltip-detail">{hovered.detail}</span>
          </>
        ) : (
          <span className="tooltip-hint">Hover or focus a bar to see what the score is based on</span>
        )}
      </div>
    </div>
  );
}
