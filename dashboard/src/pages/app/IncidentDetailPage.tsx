import { useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Cpu,
  Eye,
  FileText,
  HelpCircle,
  History,
  ListChecks,
  MessageSquare,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  UserRound,
  XCircle,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { api } from "../../api/http";
import { RankingScoreChart } from "../../components/PixelCharts";
import { PixelAlertIcon, PixelNodeIcon, PixelTerminalIcon } from "../../components/PixelIcons";
import { CopyButton, DataState, ErrorAlert, Field, SeverityBadge, StatusBadge, Tabs } from "../../components/ui";
import { useAuth } from "../../context/AuthContext";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useAction, useApi } from "../../hooks/useApi";
import { DETECTOR_LABELS, formatDateTime, formatRelative, formatTime, KIND_LABELS, signalLabel, signalValue } from "../../lib/format";
import type { Candidate, EvidenceItem, IncidentDetail, Report } from "../../types";

const FACTOR_LABELS: Record<string, string> = {
  error_origin: "Failing traces originate here",
  dependency: "Position in dependency graph",
  latency_origin: "Added latency is its own",
  deployment: "Recent deployment or change",
  temporal: "Failed first",
  magnitude: "Size of deviation",
  resource: "Resource pressure",
  logs: "Error logs",
  history: "Similar past incidents",
};

type Verdict = "correct" | "incorrect" | "uncertain";
type EvidenceKind = "all" | EvidenceItem["kind"];

/** Evidence keys rendered as links to the evidence list on the same page. */
function Cites({ keys, onPick }: { keys: string[]; onPick: (key: string) => void }) {
  return (
    <>
      {keys.map((key) => (
        <a key={key} href={`#evidence-${key}`} className="cite" onClick={() => onPick(key)} title={`Show evidence ${key}`}>
          {key}
        </a>
      ))}
    </>
  );
}

function CandidateCard({ candidate }: { candidate: Candidate }) {
  const isPrimary = candidate.rank === 1;
  const factors = Object.entries(candidate.factors).sort(([, a], [, b]) => b.weight * b.value - a.weight * a.value);
  return (
    <article className={`glass-card rca-card ${isPrimary ? "rca-card--primary" : ""} stack`}>
      <div className="rc-header">
        <div className="badges">
          <span className={`rank-pill ${isPrimary ? "rank-pill--primary" : ""}`}>Rank #{candidate.rank}</span>
          <span className="service-chip">
            <PixelNodeIcon size={11} />
            <span>{candidate.service.replace(/^ext:/, "")}</span>
          </span>
          <span className="badge category-badge">{candidate.category}</span>
          {candidate.service.startsWith("ext:") && <span className="badge badge-neutral">not instrumented</span>}
          {candidate.is_symptom && <span className="badge badge-neutral">likely downstream symptom</span>}
        </div>
        <span className="small muted">
          Ranking score <strong className="confidence-value mono">{candidate.score.toFixed(2)}</strong>
        </span>
      </div>
      <p>{candidate.explanation}</p>
      <details>
        <summary className="evidence-section-label">Scoring factors ({factors.filter(([, f]) => f.available).length} with data)</summary>
        <div className="factor-grid" style={{ marginTop: "0.7rem" }}>
          {factors.map(([name, factor]) => (
            <div key={name} style={{ display: "contents" }} className={factor.available ? "" : "factor-unavailable"}>
              <span>{FACTOR_LABELS[name] ?? name}</span>
              <span className="pixel-hbar-track" aria-hidden="true">
                <span className={`pixel-hbar-fill ${isPrimary ? "pixel-hbar-fill--purple" : "pixel-hbar-fill--blue"}`} style={{ width: `${Math.round(factor.value * 100)}%` }} />
                <span className="pixel-hbar-segments" />
              </span>
              <span className="mono small">{factor.available ? factor.value.toFixed(2) : "n/a"}</span>
              {(factor.note || !factor.available) && <span className="factor-note muted small">{factor.available ? factor.note : "No data available for this factor in this incident."}</span>}
            </div>
          ))}
        </div>
        <p className="muted small mono" style={{ marginTop: "0.5rem" }}>
          ranker {candidate.ranker_version} · weights are fixed and listed in the documentation
        </p>
      </details>
    </article>
  );
}

function ReportView({ report, onPick }: { report: Report; onPick: (key: string) => void }) {
  const c = report.content;
  const root = c.probable_root_cause;
  return (
    <section id="report" className="glass-card report-card stack">
      <div className="rc-header report-header">
        <h2 className="section-heading">
          <FileText size={18} className="section-heading-icon" aria-hidden="true" />
          <span>Investigation report</span>
          <span className="count-pill mono">v{report.version}</span>
        </h2>
        <span className="generator-badge mono small">{report.is_llm ? `LLM-generated · ${report.generator}` : "Deterministic report · not LLM-generated"}</span>
      </div>
      {!report.is_llm && typeof report.validation.llm === "string" && !["disabled", "pending", "superseded"].includes(report.validation.llm) && (
        <div className="notice notice--warn small">An LLM report was not used: {String(report.validation.llm)}. This rule-based report is built directly from the evidence below.</div>
      )}

      <div className="report-grid">
        <div className="report-block">
          <h3 className="report-subheading">Summary</h3>
          <p>{c.incident_summary}</p>
        </div>
        <div className="report-block report-block--impact">
          <h3 className="report-subheading">
            <PixelAlertIcon size={13} />
            <span>Most probable root cause{root.uncertain ? " (uncertain)" : ""}</span>
          </h3>
          <p>
            {root.statement}
            <Cites keys={root.evidence} onPick={onPick} />
          </p>
        </div>
      </div>

      {c.uncertainty.length > 0 && (
        <div className="report-section">
          <h3 className="report-subheading">
            <HelpCircle size={13} aria-hidden="true" /> Uncertainty and missing information
          </h3>
          <ul className="report-list">
            {c.uncertainty.map((item, i) => (
              <li key={i}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="report-section">
        <h3 className="report-subheading">Observed symptoms</h3>
        <ul className="report-list">
          {c.symptoms.map((s, i) => (
            <li key={i}>
              {s.text}
              <Cites keys={s.evidence} onPick={onPick} />
            </li>
          ))}
        </ul>
      </div>

      {c.alternatives.length > 0 && (
        <div className="report-section">
          <h3 className="report-subheading">Alternative causes considered</h3>
          <ul className="report-list">
            {c.alternatives.map((a, i) => (
              <li key={i}>
                <strong>{a.service}</strong> — {a.statement} <span className="muted">{a.why_less_likely}</span>
                <Cites keys={a.evidence} onPick={onPick} />
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="report-section">
        <h3 className="report-subheading">Timeline from evidence</h3>
        <ul className="timeline-list">
          {c.timeline.map((item, i) => (
            <li key={i} className="timeline-item">
              <span className="timeline-node" aria-hidden="true" />
              <span className="timeline-time mono muted small">{formatTime(item.time)}</span>
              <span className="timeline-event">
                {item.event}
                <Cites keys={item.evidence} onPick={onPick} />
              </span>
            </li>
          ))}
        </ul>
      </div>

      <div className="report-section">
        <h3 className="report-subheading">Suggested mitigation steps</h3>
        <p className="muted small">Suggestions only. SentinelAI does not change your systems; each step needs a person to review and carry it out.</p>
        <ol className="action-list">
          {c.mitigations.map((m, i) => (
            <li key={i} className="action-item">
              <span className="action-step mono">{String(i + 1).padStart(2, "0")}</span>
              <span>
                {m.action} <span className="muted">{m.rationale}</span>
                <Cites keys={m.evidence} onPick={onPick} />
              </span>
            </li>
          ))}
        </ol>
      </div>

      {c.verification.length > 0 && (
        <div className="report-section">
          <h3 className="report-subheading">
            <ListChecks size={13} aria-hidden="true" /> How to verify recovery
          </h3>
          <ul className="report-list">
            {c.verification.map((v, i) => (
              <li key={i}>{v}</li>
            ))}
          </ul>
        </div>
      )}
      <p className="muted small">
        {c.score_note} Generated {formatDateTime(report.created_at)}
        {report.is_llm ? ` · ${report.input_tokens + report.output_tokens} tokens · ${report.latency_ms} ms` : ""}.
      </p>
    </section>
  );
}

export default function IncidentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { user } = useAuth();
  const { orgPath, can } = useWorkspace();
  const path = orgPath && id ? `${orgPath}/incidents/${id}` : null;
  const { data: incident, error, loading, reload } = useApi<IncidentDetail>(path, undefined, 15_000);
  const members = useApi<Array<{ user_id: string; full_name: string }>>(orgPath && can("developer") ? `${orgPath}/members` : null);

  const [evidenceKind, setEvidenceKind] = useState<EvidenceKind>("all");
  const [highlight, setHighlight] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [comment, setComment] = useState("");
  const [fbTarget, setFbTarget] = useState("");
  const [actual, setActual] = useState("");
  const [fbComment, setFbComment] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const canAct = can("developer");

  const action = useAction(async (fn: () => Promise<unknown>, done?: string) => {
    await fn();
    setNotice(done ?? null);
    reload();
  });
  const act = (name: string) => action.run(() => api.post(`${path}/actions/${name}`, { note }), undefined).then(() => setNote(""));

  const pickEvidence = (key: string) => {
    setEvidenceKind("all");
    setHighlight(key);
  };

  const sendFeedback = (verdict: Verdict) =>
    action
      .run(
        () =>
          api.post(`${path}/feedback`, {
            target: "root_cause",
            verdict,
            candidate_id: fbTarget || incident?.candidates[0]?.id || null,
            actual_service: actual.trim() || null,
            comment: fbComment.trim() || null,
          }),
        `Feedback recorded: ${verdict}`
      )
      .then(() => {
        setFbComment("");
        setActual("");
      });

  if (loading || error || !incident) {
    return (
      <div className="stack">
        <Link to="/app/incidents" className="back-link">
          <ArrowLeft size={15} aria-hidden="true" />
          <span>Back to incidents</span>
        </Link>
        <DataState loading={loading} error={error ?? (incident ? null : "Incident not found")} onRetry={reload} loadingLabel="LOADING INCIDENT...">
          {null}
        </DataState>
      </div>
    );
  }

  const evidence = incident.evidence.filter((e) => evidenceKind === "all" || e.kind === evidenceKind);
  const kinds = Array.from(new Set(incident.evidence.map((e) => e.kind)));
  const status = incident.status;

  return (
    <div className="stack-lg">
      <div className="detail-nav-row">
        <Link to={status === "resolved" ? "/app/incidents/history" : "/app/incidents"} className="back-link">
          <ArrowLeft size={15} aria-hidden="true" />
          <span>Back to incidents</span>
        </Link>
        <span className="detail-record-tag mono muted small">
          {incident.project_name} / {incident.environment_name} · INCIDENT #{incident.number}
        </span>
      </div>

      {/* Overview and lifecycle */}
      <section id="overview" className={`glass-card detail-overview incident-card--${incident.severity} stack`}>
        <div className="incident-card-top">
          <div className="badges">
            <SeverityBadge severity={incident.severity} />
            <StatusBadge status={status} />
            <span className="incident-id mono">#{incident.number}</span>
            {incident.analysis_pending && <span className="badge badge-neutral">analysis in progress</span>}
          </div>
          <div className="detail-timestamps muted small mono">
            <span className="timestamp-item" title={formatDateTime(incident.started_at)}>
              <Clock size={12} aria-hidden="true" />
              <span>Started {formatDateTime(incident.started_at)}</span>
            </span>
            {incident.signals_recovered_at && status !== "resolved" && (
              <span className="timestamp-item">
                <CheckCircle2 size={12} aria-hidden="true" />
                <span>Signals recovered {formatRelative(incident.signals_recovered_at)}</span>
              </span>
            )}
            {incident.resolved_at && (
              <span className="timestamp-item timestamp-item--resolved">
                <CheckCircle2 size={12} aria-hidden="true" />
                <span>Resolved {formatDateTime(incident.resolved_at)}</span>
              </span>
            )}
          </div>
        </div>
        <h1 className="detail-title">{incident.title}</h1>
        <p className="detail-summary">{incident.summary || "Analysis has not completed yet."}</p>
        <div className="service-chips">
          {incident.affected_services.map((svc) => (
            <Link key={svc} to={`/app/services/${encodeURIComponent(svc)}`} className="service-chip">
              <PixelNodeIcon size={11} />
              <span>{svc}</span>
            </Link>
          ))}
        </div>
        {incident.analysis_error && <ErrorAlert message={`The last analysis attempt failed: ${incident.analysis_error}`} />}

        <div className="action-bar">
          <span className="small muted">
            <UserRound size={13} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> {incident.assignee_name ? `Assigned to ${incident.assignee_name}` : "Unassigned"}
          </span>
          {canAct && (
            <>
              <select
                value={incident.assignee_id ?? ""}
                onChange={(e) => action.run(() => api.patch(`${path}/assignee`, { assignee_id: e.target.value || null }))}
                aria-label="Assign incident"
                disabled={action.pending}
              >
                <option value="">Unassigned</option>
                {(members.data ?? []).map((m) => (
                  <option key={m.user_id} value={m.user_id}>
                    {m.full_name}
                    {m.user_id === user?.id ? " (me)" : ""}
                  </option>
                ))}
              </select>
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Optional note for the timeline" aria-label="Note for the status change" maxLength={500} />
              {status === "open" && (
                <button type="button" className="btn btn-secondary btn-compact" disabled={action.pending} onClick={() => act("acknowledge")}>
                  <Eye size={14} aria-hidden="true" />
                  <span>Acknowledge</span>
                </button>
              )}
              {(status === "open" || status === "acknowledged") && (
                <button type="button" className="btn btn-secondary btn-compact" disabled={action.pending} onClick={() => act("investigate")}>
                  <Search size={14} aria-hidden="true" />
                  <span>Start investigating</span>
                </button>
              )}
              {status !== "resolved" ? (
                <button type="button" className="btn btn-success btn-compact" disabled={action.pending} onClick={() => act("resolve")}>
                  <CheckCircle2 size={14} aria-hidden="true" />
                  <span>Resolve</span>
                </button>
              ) : (
                <button type="button" className="btn btn-secondary btn-compact" disabled={action.pending} onClick={() => act("reopen")}>
                  <RotateCcw size={14} aria-hidden="true" />
                  <span>Reopen</span>
                </button>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-compact"
                disabled={action.pending || incident.analysis_pending}
                onClick={() => action.run(() => api.post(`${path}/analysis`), "A new analysis was queued; it usually completes within a few seconds.")}
                title="Re-rank root causes and regenerate the report from current telemetry"
              >
                <RefreshCw size={14} aria-hidden="true" />
                <span>Re-run analysis</span>
              </button>
            </>
          )}
        </div>
        {action.error && <ErrorAlert message={action.error} />}
        {notice && (
          <div className="alert alert-info" role="status">
            {notice}
          </div>
        )}
      </section>

      {/* Root-cause candidates */}
      <section id="root-causes" className="stack">
        <div className="section-heading-row">
          <h2 className="section-heading">
            <Cpu size={18} className="section-heading-icon" aria-hidden="true" />
            <span>Root-cause candidates</span>
            <span className="count-pill mono">{incident.candidates.length}</span>
          </h2>
          <span className="muted small mono">ORDERED BY RANKING SCORE</span>
        </div>
        {incident.root_cause_uncertain && incident.candidates.length > 0 && (
          <div className="notice notice--warn">
            <AlertTriangle size={14} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> The root cause is uncertain. Treat the ranking as a starting point, not a conclusion
            {incident.report?.content.uncertainty.length ? `: ${incident.report.content.uncertainty[0]}` : "."}
          </div>
        )}
        {incident.candidates.length === 0 ? (
          <div className="glass-card muted">{incident.analysis_pending ? "Root-cause analysis is running." : "No candidates were identified."}</div>
        ) : (
          <>
            <RankingScoreChart candidates={incident.candidates} />
            {incident.candidates.map((c) => (
              <CandidateCard key={c.id} candidate={c} />
            ))}
          </>
        )}
      </section>

      {incident.report && <ReportView report={incident.report} onPick={pickEvidence} />}

      {/* Evidence */}
      <section id="evidence" className="stack">
        <div className="section-heading-row">
          <h2 className="section-heading">
            <PixelTerminalIcon size={16} />
            <span>Evidence</span>
            <span className="count-pill mono">{incident.evidence.length}</span>
          </h2>
          <span className="muted small mono">RECORDED TELEMETRY, MOST RELEVANT FIRST</span>
        </div>
        {incident.evidence.length > 0 && (
          <Tabs
            label="Evidence type"
            value={evidenceKind}
            onChange={setEvidenceKind}
            tabs={[{ id: "all" as EvidenceKind, label: "All", count: incident.evidence.length }, ...kinds.map((k) => ({ id: k as EvidenceKind, label: k, count: incident.evidence.filter((e) => e.kind === k).length }))]}
          />
        )}
        {evidence.length === 0 ? (
          <div className="glass-card muted">No evidence has been collected yet.</div>
        ) : (
          <div className="stack-sm">
            {evidence.map((ev) => {
              const traceId = typeof ev.ref.trace_id === "string" ? ev.ref.trace_id : null;
              const relatedIncident = typeof ev.ref.incident_id === "string" ? ev.ref.incident_id : null;
              return (
                <div key={ev.id} id={`evidence-${ev.key}`} className={`evidence-box ${highlight === ev.key ? "is-highlighted" : ""}`}>
                  <div className="evidence-meta">
                    <span className="cite">{ev.key}</span>
                    <span className={`badge ev-${ev.kind === "incident" || ev.kind === "runbook" ? "deployment" : ev.kind}`}>{ev.kind}</span>
                    {ev.service && <span className="service-chip">{ev.service}</span>}
                    <span className="small evidence-summary">{ev.summary}</span>
                    <span className="evidence-right-meta">
                      {ev.ts && <span className="muted small mono">{formatTime(ev.ts)}</span>}
                      {traceId && (
                        <Link to={`/app/traces/${traceId}`} className="small">
                          Open trace
                        </Link>
                      )}
                      {relatedIncident && (
                        <Link to={`/app/incidents/${relatedIncident}`} className="small">
                          Open incident
                        </Link>
                      )}
                      <CopyButton value={ev.snippet} label="Copy evidence" />
                    </span>
                  </div>
                  {ev.snippet && <pre className="evidence-snippet">{ev.snippet}</pre>}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Anomalies */}
      <section id="anomalies" className="stack">
        <h2 className="section-heading">
          <ShieldAlert size={18} className="section-heading-icon" aria-hidden="true" />
          <span>Correlated anomalies</span>
          <span className="count-pill mono">{incident.anomalies.length}</span>
        </h2>
        <div className="glass-card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Started</th>
                <th>Service</th>
                <th>Signal</th>
                <th>Detector</th>
                <th>Severity</th>
                <th className="num">Value</th>
                <th className="num">Baseline</th>
                <th>State</th>
              </tr>
            </thead>
            <tbody>
              {incident.anomalies.map((a) => (
                <tr key={a.id}>
                  <td className="mono small">{formatTime(a.started_at)}</td>
                  <td>{a.service}</td>
                  <td>
                    {signalLabel(a.signal)}
                    {a.kind !== "failure" && <span className="muted small"> · {KIND_LABELS[a.kind] ?? a.kind}</span>}
                  </td>
                  <td className="small" title={`model ${a.model_version}`}>
                    {DETECTOR_LABELS[a.detector] ?? a.detector}
                  </td>
                  <td>
                    <SeverityBadge severity={a.severity} />
                  </td>
                  <td className="num">{signalValue(a.signal, a.value)}</td>
                  <td className="num">{signalValue(a.signal, a.baseline)}</td>
                  <td className="small">{a.suppressed ? "dismissed" : a.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Timeline */}
      <section id="timeline" className="glass-card stack">
        <h2 className="section-heading">
          <History size={18} className="section-heading-icon" aria-hidden="true" />
          <span>Incident timeline</span>
        </h2>
        <ul className="timeline-list">
          {incident.timeline.map((entry) => (
            <li key={entry.id} className="timeline-item">
              <span className="timeline-node" aria-hidden="true" />
              <span className="timeline-time mono muted small" title={formatDateTime(entry.occurred_at)}>
                {formatTime(entry.occurred_at)}
              </span>
              <span className="badge badge-neutral">{entry.kind.replace(/_/g, " ")}</span>
              <span className="timeline-event">
                {entry.kind === "comment" && entry.actor && <span className="timeline-actor">{entry.actor}: </span>}
                {entry.message}
              </span>
            </li>
          ))}
        </ul>
        {canAct && (
          <form
            className="form-actions"
            onSubmit={(e) => {
              e.preventDefault();
              if (comment.trim()) void action.run(() => api.post(`${path}/timeline/comments`, { message: comment.trim() })).then(() => setComment(""));
            }}
          >
            <input value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Add a note to the timeline" aria-label="Timeline note" maxLength={4000} style={{ flex: 1, minWidth: "12rem" }} />
            <button type="submit" className="btn btn-secondary btn-compact" disabled={action.pending || !comment.trim()}>
              Add note
            </button>
          </form>
        )}
      </section>

      {/* Feedback */}
      <section id="feedback" className="glass-card feedback-card stack">
        <div className="rc-header">
          <h2 className="section-heading">
            <MessageSquare size={18} className="section-heading-icon" aria-hidden="true" />
            <span>Was the root-cause ranking right?</span>
          </h2>
          <span className="muted small mono">USED FOR EVALUATION AND FUTURE RANKING</span>
        </div>
        {!canAct ? (
          <div className="readonly-callout">
            <ShieldAlert size={16} aria-hidden="true" />
            <p className="muted">Your role is read-only. Developers, admins and owners can submit feedback.</p>
          </div>
        ) : incident.candidates.length === 0 ? (
          <p className="muted">Feedback becomes available once candidates have been ranked.</p>
        ) : (
          <div className="stack">
            <div className="form-grid">
              <Field label="Candidate being rated">
                <select value={fbTarget || incident.candidates[0].id} onChange={(e) => setFbTarget(e.target.value)}>
                  {incident.candidates.map((c) => (
                    <option key={c.id} value={c.id}>
                      #{c.rank} — {c.service} ({c.category})
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Actual root-cause service (if different)" hint="Recorded as ground truth for similar future incidents.">
                <input value={actual} onChange={(e) => setActual(e.target.value)} list="incident-services" placeholder="e.g. db-service" maxLength={128} />
                <datalist id="incident-services">
                  {incident.candidates.map((c) => (
                    <option key={c.id} value={c.service} />
                  ))}
                </datalist>
              </Field>
            </div>
            <Field label="Notes (optional)">
              <textarea rows={2} value={fbComment} onChange={(e) => setFbComment(e.target.value)} placeholder="What confirmed or contradicted the ranking?" maxLength={4000} />
            </Field>
            <div className="feedback-actions">
              <button type="button" className="btn btn-success" disabled={action.pending} onClick={() => sendFeedback("correct")}>
                <CheckCircle2 size={15} aria-hidden="true" />
                <span>Correct</span>
              </button>
              <button type="button" className="btn btn-danger" disabled={action.pending} onClick={() => sendFeedback("incorrect")}>
                <XCircle size={15} aria-hidden="true" />
                <span>Incorrect</span>
              </button>
              <button type="button" className="btn btn-secondary" disabled={action.pending} onClick={() => sendFeedback("uncertain")}>
                <HelpCircle size={15} aria-hidden="true" />
                <span>Not sure</span>
              </button>
            </div>
          </div>
        )}
        {incident.feedback.length > 0 && (
          <div className="stack-sm feedback-history">
            <div className="evidence-section-label">
              <span>Feedback history ({incident.feedback.length})</span>
            </div>
            {incident.feedback.map((fb) => (
              <div key={fb.id} className="feedback-item">
                <div className="badges">
                  <span className={`badge fb-${fb.verdict}`}>{fb.verdict}</span>
                  <strong>{fb.user ?? "Former member"}</strong>
                  {fb.candidate_service && <span className="service-chip">{fb.candidate_service}</span>}
                  {fb.actual_service && <span className="small">actual: {fb.actual_service}</span>}
                  <span className="muted small mono">{formatDateTime(fb.created_at)}</span>
                </div>
                {fb.comment && <p className="small feedback-comment">{fb.comment}</p>}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
