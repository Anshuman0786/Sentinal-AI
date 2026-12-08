import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Clock,
  Filter,
  RotateCcw,
  ShieldCheck,
} from "lucide-react";
import { Link } from "react-router-dom";
import { getIncidents } from "../api/client";
import { IncidentTelemetryCharts } from "../components/PixelCharts";
import { PixelAlertIcon, PixelNodeIcon } from "../components/PixelIcons";
import { PixelLoader } from "../components/PixelLoader";
import type { IncidentSummary } from "../types";

export function IncidentListPage() {
  const [incidents, setIncidents] = useState<IncidentSummary[]>([]);
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getIncidents()
      .then((data) => {
        if (!cancelled) {
          setIncidents(data);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load incidents");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const filtered = useMemo(() => {
    return incidents.filter((inc) => {
      const matchSeverity =
        severityFilter === "all" || inc.severity === severityFilter;
      const matchStatus = statusFilter === "all" || inc.status === statusFilter;
      return matchSeverity && matchStatus;
    });
  }, [incidents, severityFilter, statusFilter]);

  const metrics = useMemo(() => {
    const resolvedCount = incidents.filter((i) => i.status === "resolved").length;
    const highUrgencyCount = incidents.filter(
      (i) => i.severity === "critical" || i.severity === "high"
    ).length;
    const services = new Set(incidents.flatMap((incident) => incident.affected_services));
    return {
      total: incidents.length,
      activeCount: incidents.length - resolvedCount,
      resolvedCount,
      highUrgencyCount,
      serviceCount: services.size,
    };
  }, [incidents]);

  const hasActiveFilter = severityFilter !== "all" || statusFilter !== "all";

  return (
    <div className="stack-lg">
      {/* Page Header & Filters */}
      <div className="page-header glass-card page-header-card">
        <div className="page-title-block">
          <div className="page-kicker">
            <PixelAlertIcon size={14} />
            <span>TELEMETRY ANOMALY STREAM</span>
          </div>
          <h1 className="page-title">Incidents</h1>
          <p className="muted">
            Grouped telemetry anomalies with ranked root-cause hypotheses.
          </p>
        </div>

        <div className="filters-wrap">
          <span className="filters-label">
            <Filter size={14} aria-hidden="true" />
            <span>FILTER</span>
          </span>
          <div className="filters">
            <select
              value={severityFilter}
              onChange={(e) => setSeverityFilter(e.target.value)}
              aria-label="Filter by severity"
            >
              <option value="all">All Severities</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter by status"
            >
              <option value="all">All Statuses</option>
              <option value="open">Open</option>
              <option value="investigating">Investigating</option>
              <option value="resolved">Resolved</option>
            </select>

            {hasActiveFilter && (
              <button
                type="button"
                className="btn btn-secondary btn-compact"
                onClick={() => {
                  setSeverityFilter("all");
                  setStatusFilter("all");
                }}
                title="Reset filters"
              >
                <RotateCcw size={13} />
                <span>Reset</span>
              </button>
            )}
          </div>
        </div>
      </div>

      {loading && <PixelLoader label="QUERYING INCIDENT TELEMETRY..." />}

      {error && (
        <div className="alert alert-error" role="alert">
          <AlertTriangle size={16} className="alert-icon" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {/* Real-data KPI Strip + Retro Pixel Telemetry Charts */}
      {!loading && !error && incidents.length > 0 && (
        <>
          <section className="kpi-grid" aria-label="Incident summary metrics">
            <div className="glass-card kpi-card kpi-card--purple">
              <div className="kpi-top">
                <span className="kpi-label">TOTAL INCIDENTS</span>
                <PixelAlertIcon size={15} className="kpi-icon" />
              </div>
              <div className="kpi-value">{metrics.total}</div>
              <div className="kpi-meta muted small">
                {filtered.length} shown in current view
              </div>
            </div>

            <div className="glass-card kpi-card kpi-card--blue">
              <div className="kpi-top">
                <span className="kpi-label">ACTIVE / OPEN</span>
                <Clock size={15} className="kpi-icon kpi-icon--blue" />
              </div>
              <div className="kpi-value">{metrics.activeCount}</div>
              <div className="kpi-meta muted small">
                {metrics.resolvedCount} resolved
              </div>
            </div>

            <div className="glass-card kpi-card kpi-card--critical">
              <div className="kpi-top">
                <span className="kpi-label">CRIT / HIGH</span>
                <AlertTriangle size={15} className="kpi-icon kpi-icon--critical" />
              </div>
              <div className="kpi-value">{metrics.highUrgencyCount}</div>
              <div className="kpi-meta muted small">Priority triage queue</div>
            </div>

            <div className="glass-card kpi-card kpi-card--success">
              <div className="kpi-top">
                <span className="kpi-label">AFFECTED SERVICES</span>
                <PixelNodeIcon size={15} className="kpi-icon kpi-icon--blue" />
              </div>
              <div className="kpi-value">{metrics.serviceCount}</div>
              <div className="kpi-meta muted small">
                <ShieldCheck size={12} style={{ verticalAlign: "-2px" }} /> Monitored
                nodes
              </div>
            </div>
          </section>

          <IncidentTelemetryCharts incidents={incidents} />
        </>
      )}

      {/* Incident List */}
      {!loading && !error && filtered.length === 0 && (
        <div className="glass-card empty-state">
          <p className="muted">No incidents match the selected filters.</p>
          {hasActiveFilter && (
            <button
              type="button"
              className="btn btn-secondary btn-compact"
              onClick={() => {
                setSeverityFilter("all");
                setStatusFilter("all");
              }}
            >
              <RotateCcw size={13} />
              <span>Clear filters</span>
            </button>
          )}
        </div>
      )}

      {!loading && !error && filtered.length > 0 && (
        <section className="stack" aria-label="Incident queue">
          <div className="section-heading-row">
            <h2 className="section-heading">
              Incident Queue <span className="count-pill mono">{filtered.length}</span>
            </h2>
            <span className="muted small mono">SORTED BY MOST RECENT</span>
          </div>

          <div className="incident-list">
            {filtered.map((inc) => (
              <Link
                key={inc.id}
                to={`/incidents/${inc.id}`}
                className={`glass-card incident-card incident-card--${inc.severity}`}
              >
                <div className="incident-card-top">
                  <div className="badges">
                    <span className={`badge sev-${inc.severity}`}>
                      {inc.severity}
                    </span>
                    <span className={`badge status-${inc.status}`}>
                      {inc.status}
                    </span>
                    <span className="incident-id mono">{inc.id}</span>
                  </div>

                  <span className="incident-time muted small mono">
                    <Clock size={12} aria-hidden="true" />
                    <span>Started {new Date(inc.started_at).toLocaleString()}</span>
                  </span>
                </div>

                <div className="incident-card-body">
                  <h3 className="incident-title">{inc.title}</h3>
                  <p className="muted incident-summary">{inc.summary}</p>
                </div>

                <div className="incident-card-footer">
                  <div className="service-chips">
                    {inc.affected_services.map((svc) => (
                      <span key={svc} className="service-chip">
                        <PixelNodeIcon size={11} />
                        <span>{svc}</span>
                      </span>
                    ))}
                  </div>

                  <span className="incident-cta">
                    <span>Inspect RCA</span>
                    <ArrowRight size={14} aria-hidden="true" />
                  </span>
                </div>
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
