import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getIncidents } from "../api/client";
import type { IncidentSummary } from "../types";

export function IncidentListPage() {
  const [incidents, setIncidents] = useState<IncidentSummary[]>([]);
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getIncidents()
      .then((data) => {
        if (!cancelled) {
          setIncidents(data);
          setError(null);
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

  const filtered = incidents.filter((inc) => {
    const matchSeverity =
      severityFilter === "all" || inc.severity === severityFilter;
    const matchStatus = statusFilter === "all" || inc.status === statusFilter;
    return matchSeverity && matchStatus;
  });

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div>
          <h1>Incidents</h1>
          <p className="muted">
            Grouped telemetry anomalies with ranked root-cause hypotheses.
          </p>
        </div>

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
        </div>
      </div>

      {loading && <div className="card muted">Loading incidents...</div>}
      {error && <div className="alert alert-error">{error}</div>}

      {!loading && !error && filtered.length === 0 && (
        <div className="card muted">No incidents match the selected filters.</div>
      )}

      <div className="stack">
        {filtered.map((inc) => (
          <Link
            key={inc.id}
            to={`/incidents/${inc.id}`}
            className="card incident-card"
          >
            <div className="incident-card-top">
              <div className="badges">
                <span className={`badge sev-${inc.severity}`}>
                  {inc.severity}
                </span>
                <span className={`badge status-${inc.status}`}>
                  {inc.status}
                </span>
                <span className="mono muted small">{inc.id}</span>
              </div>
              <span className="muted small">
                Started {new Date(inc.started_at).toLocaleString()}
              </span>
            </div>

            <h2>{inc.title}</h2>
            <p className="muted">{inc.summary}</p>

            <div className="service-chips">
              {inc.affected_services.map((svc) => (
                <span key={svc} className="service-chip">
                  {svc}
                </span>
              ))}
            </div>
          </Link>
        ))}
      </div>
    </div>
  );
}
