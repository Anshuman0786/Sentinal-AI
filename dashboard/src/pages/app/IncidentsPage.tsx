import { AlertTriangle, ArrowRight, Clock, Filter, RotateCcw, Search, UserRound } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { IncidentTelemetryCharts } from "../../components/PixelCharts";
import { PixelAlertIcon, PixelNodeIcon } from "../../components/PixelIcons";
import { DataState, Kpi, PageHeader, Pagination, SeverityBadge, StatusBadge } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useApi } from "../../hooks/useApi";
import { formatDateTime, formatRelative } from "../../lib/format";
import type { IncidentSummary, Paged } from "../../types";

const PAGE_SIZE = 20;

/**
 * Incident queue. With `history` it lists resolved incidents instead of active ones.
 * Filters are kept in the URL so a view can be shared or bookmarked.
 */
export default function IncidentsPage({ history = false }: { history?: boolean }) {
  const { orgPath, env, project, refreshMs } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const scope = params.get("scope") ?? "env";
  const status = params.get("status") ?? (history ? "resolved" : "active");
  const severity = params.get("severity") ?? "";
  const q = params.get("q") ?? "";
  const sort = params.get("sort") ?? (history ? "recent" : "severity");
  const offset = Number(params.get("offset") ?? 0);

  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    if (!("offset" in changes)) next.delete("offset");
    setParams(next, { replace: true });
  };

  const { data, error, loading, reload } = useApi<Paged<IncidentSummary>>(
    orgPath ? `${orgPath}/incidents` : null,
    {
      status: status === "all" ? undefined : status,
      severity,
      q,
      sort,
      limit: PAGE_SIZE,
      offset,
      env_id: scope === "env" ? env?.id : undefined,
      project_id: scope === "project" ? project?.id : undefined,
    },
    refreshMs
  );
  const incidents = data?.items ?? [];
  const hasFilter = Boolean(severity || q || params.get("status") || scope !== "env");

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={history ? "RESOLVED INCIDENTS" : "CORRELATED ANOMALIES"}
        title={history ? "Incident history" : "Incidents"}
        description={
          history
            ? "Past incidents with their root-cause analysis and engineer feedback."
            : "Related anomalies grouped into incidents, each with ranked root-cause candidates and an investigation report."
        }
        icon={<PixelAlertIcon size={14} />}
        actions={
          <div className="filters-wrap">
            <span className="filters-label">
              <Filter size={14} aria-hidden="true" />
              <span>FILTER</span>
            </span>
            <div className="filters">
              <select value={scope} onChange={(e) => update({ scope: e.target.value === "env" ? "" : e.target.value })} aria-label="Scope">
                <option value="env">This environment</option>
                <option value="project">This project</option>
                <option value="org">All projects</option>
              </select>
              <select value={status} onChange={(e) => update({ status: e.target.value })} aria-label="Filter by status">
                <option value="active">Active</option>
                <option value="open">Open</option>
                <option value="acknowledged">Acknowledged</option>
                <option value="investigating">Investigating</option>
                <option value="resolved">Resolved</option>
                <option value="all">All statuses</option>
              </select>
              <select value={severity} onChange={(e) => update({ severity: e.target.value })} aria-label="Filter by severity">
                <option value="">All severities</option>
                <option value="critical">Critical</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
              <select value={sort} onChange={(e) => update({ sort: e.target.value })} aria-label="Sort order">
                <option value="severity">Sort: severity</option>
                <option value="recent">Sort: newest</option>
                <option value="oldest">Sort: oldest</option>
                <option value="updated">Sort: last updated</option>
              </select>
              {hasFilter && (
                <button type="button" className="btn btn-secondary btn-compact" onClick={() => setParams({}, { replace: true })} title="Reset filters">
                  <RotateCcw size={13} />
                  <span>Reset</span>
                </button>
              )}
            </div>
          </div>
        }
      />

      <form
        className="glass-card search-row"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          update({ q: String(new FormData(e.currentTarget).get("q") ?? "").trim() });
        }}
      >
        <Search size={15} aria-hidden="true" className="muted" />
        <input name="q" type="search" defaultValue={q} key={q} placeholder="Search title, summary or root-cause service" aria-label="Search incidents" />
        <button type="submit" className="btn btn-secondary btn-compact">
          Search
        </button>
      </form>

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="QUERYING INCIDENTS..."
        empty={incidents.length === 0}
        emptyTitle={hasFilter ? "No incidents match these filters" : history ? "No resolved incidents yet" : "No active incidents"}
        emptyBody={
          hasFilter
            ? "Try widening the scope or clearing filters."
            : history
              ? "Resolved incidents are kept here with their analysis."
              : "SentinelAI opens an incident automatically when it detects anomalous behaviour in connected services."
        }
      >
        {data && (
          <>
            <section className="kpi-grid" aria-label="Incidents in this view">
              <Kpi label="MATCHING INCIDENTS" value={data.total} meta={`${incidents.length} on this page`} icon={<PixelAlertIcon size={15} className="kpi-icon" />} />
              <Kpi
                label="CRIT / HIGH ON PAGE"
                tone="critical"
                value={incidents.filter((i) => i.severity === "critical" || i.severity === "high").length}
                meta="Priority triage queue"
                icon={<AlertTriangle size={15} className="kpi-icon kpi-icon--critical" />}
              />
              <Kpi label="UNASSIGNED ON PAGE" tone="blue" value={incidents.filter((i) => !i.assignee_id && i.status !== "resolved").length} meta="Active without an owner" icon={<UserRound size={15} className="kpi-icon kpi-icon--blue" />} />
              <Kpi
                label="SERVICES ON PAGE"
                tone="success"
                value={new Set(incidents.flatMap((i) => i.affected_services)).size}
                meta="Distinct affected services"
                icon={<PixelNodeIcon size={15} className="kpi-icon kpi-icon--blue" />}
              />
            </section>

            <IncidentTelemetryCharts incidents={incidents} />

            <section className="stack" aria-label="Incident queue">
              <div className="section-heading-row">
                <h2 className="section-heading">
                  {history ? "Resolved incidents" : "Incident queue"} <span className="count-pill mono">{data.total}</span>
                </h2>
              </div>
              <div className="incident-list">
                {incidents.map((inc) => (
                  <Link key={inc.id} to={`/app/incidents/${inc.id}`} className={`glass-card incident-card incident-card--${inc.severity}`}>
                    <div className="incident-card-top">
                      <div className="badges">
                        <SeverityBadge severity={inc.severity} />
                        <StatusBadge status={inc.status} />
                        <span className="incident-id mono">#{inc.number}</span>
                        {inc.analysis_pending && <span className="badge badge-neutral">analysing</span>}
                      </div>
                      <span className="incident-time muted small mono" title={formatDateTime(inc.started_at)}>
                        <Clock size={12} aria-hidden="true" />
                        <span>Started {formatRelative(inc.started_at)}</span>
                      </span>
                    </div>
                    <div className="incident-card-body">
                      <h3 className="incident-title">{inc.title}</h3>
                      <p className="muted incident-summary">
                        {inc.root_cause_service
                          ? `Probable origin: ${inc.root_cause_service}${inc.root_cause_uncertain ? " (uncertain)" : ""}.`
                          : "Root-cause analysis pending."}
                        {inc.assignee_name ? ` Assigned to ${inc.assignee_name}.` : ""}
                      </p>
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
                        <span>Investigate</span>
                        <ArrowRight size={14} aria-hidden="true" />
                      </span>
                    </div>
                  </Link>
                ))}
              </div>
              <Pagination total={data.total} limit={PAGE_SIZE} offset={offset} onChange={(next) => update({ offset: next ? String(next) : "" })} />
            </section>
          </>
        )}
      </DataState>
    </div>
  );
}
