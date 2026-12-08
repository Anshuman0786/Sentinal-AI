import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Cpu,
  FileText,
  HelpCircle,
  MessageSquare,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { getIncidentDetail, submitFeedback } from "../api/client";
import { RootCauseConfidenceChart } from "../components/PixelCharts";
import {
  PixelAlertIcon,
  PixelNodeIcon,
  PixelTerminalIcon,
} from "../components/PixelIcons";
import { PixelLoader } from "../components/PixelLoader";
import { useAuth } from "../context/AuthContext";
import type { FeedbackVerdict, IncidentDetail } from "../types";

export function IncidentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { user } = useAuth();

  const [incident, setIncident] = useState<IncidentDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [rootCauseSelection, setSelectedRootCauseId] = useState("");
  const selectedRootCauseId = rootCauseSelection || incident?.root_causes[0]?.id || "";
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedbackNotice, setFeedbackNotice] = useState<string | null>(null);
  const [copiedEvidenceId, setCopiedEvidenceId] = useState<string | null>(null);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    setLoading(true);
    setSelectedRootCauseId("");

    getIncidentDetail(id)
      .then((data) => {
        if (cancelled) return;
        setIncident(data);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load incident");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [id]);

  const canSubmitFeedback = user?.role === "admin" || user?.role === "engineer";

  const handleFeedback = async (verdict: FeedbackVerdict) => {
    if (!incident) return;
    setSubmitting(true);
    setFeedbackNotice(null);
    try {
      const created = await submitFeedback({
        incident_id: incident.id,
        root_cause_id: selectedRootCauseId || null,
        verdict,
        comment: comment.trim() || undefined,
      });
      setIncident({
        ...incident,
        feedback: [created, ...incident.feedback],
      });
      setComment("");
      setFeedbackNotice(`Feedback recorded: "${verdict}"`);
    } catch (err) {
      setFeedbackNotice(
        err instanceof Error ? err.message : "Failed to submit feedback"
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleCopySnippet = async (evId: string, snippet: string) => {
    try {
      await navigator.clipboard.writeText(snippet);
      setCopiedEvidenceId(evId);
      window.setTimeout(() => {
        setCopiedEvidenceId((prev) => (prev === evId ? null : prev));
      }, 1600);
    } catch {
      // Clipboard unavailable in restricted context; ignore silently
    }
  };

  if (loading) {
    return <PixelLoader label="LOADING INCIDENT DOSSIER..." />;
  }

  if (error || !incident) {
    return (
      <div className="stack">
        <Link to="/incidents" className="back-link">
          <ArrowLeft size={15} aria-hidden="true" />
          <span>Back to Incidents</span>
        </Link>
        <div className="alert alert-error" role="alert">
          <AlertTriangle size={16} className="alert-icon" aria-hidden="true" />
          <span>{error || "Incident not found"}</span>
        </div>
      </div>
    );
  }

  return (
    <div className="stack-lg">
      <div className="detail-nav-row">
        <Link to="/incidents" className="back-link">
          <ArrowLeft size={15} aria-hidden="true" />
          <span>Back to Incidents</span>
        </Link>
        <span className="detail-record-tag mono muted small">
          RECORD // {incident.id}
        </span>
      </div>

      {/* Incident Overview */}
      <section
        id="overview"
        className={`glass-card detail-overview incident-card--${incident.severity} stack`}
      >
        <div className="incident-card-top">
          <div className="badges">
            <span className={`badge sev-${incident.severity}`}>
              {incident.severity}
            </span>
            <span className={`badge status-${incident.status}`}>
              {incident.status}
            </span>
            <span className="incident-id mono">{incident.id}</span>
          </div>
          <div className="detail-timestamps muted small mono">
            <span className="timestamp-item">
              <Clock size={12} aria-hidden="true" />
              <span>Started {new Date(incident.started_at).toLocaleString()}</span>
            </span>
            {incident.resolved_at && (
              <span className="timestamp-item timestamp-item--resolved">
                <CheckCircle2 size={12} aria-hidden="true" />
                <span>
                  Resolved {new Date(incident.resolved_at).toLocaleString()}
                </span>
              </span>
            )}
          </div>
        </div>

        <h1 className="detail-title">{incident.title}</h1>
        <p className="detail-summary">{incident.summary}</p>

        <div className="service-chips">
          {incident.affected_services.map((svc) => (
            <span key={svc} className="service-chip">
              <PixelNodeIcon size={11} />
              <span>{svc}</span>
            </span>
          ))}
        </div>
      </section>

      {/* Ranked Root Causes & Evidence */}
      <section id="root-causes" className="stack">
        <div className="section-heading-row">
          <h2 className="section-heading">
            <Cpu size={18} className="section-heading-icon" aria-hidden="true" />
            <span>Ranked Root Causes</span>
            <span className="count-pill mono">{incident.root_causes.length}</span>
          </h2>
          <span className="muted small mono">CONFIDENCE ORDERED</span>
        </div>

        <RootCauseConfidenceChart rootCauses={incident.root_causes} />

        {incident.root_causes.map((rc) => {
          const pct = Math.round(rc.confidence * 100);
          const segmentsFilled = Math.max(1, Math.round(rc.confidence * 10));
          const isPrimary = rc.rank === 1;

          return (
            <article
              key={rc.id}
              className={`glass-card rca-card ${isPrimary ? "rca-card--primary" : ""} stack`}
            >
              <div className="rc-header">
                <div className="badges">
                  <span
                    className={`rank-pill ${isPrimary ? "rank-pill--primary" : ""}`}
                  >
                    Rank #{rc.rank}
                  </span>
                  <span className="service-chip">
                    <PixelNodeIcon size={11} />
                    <span>{rc.service}</span>
                  </span>
                  <span className="badge category-badge">{rc.category}</span>
                </div>

                <div className="confidence-wrap">
                  <span className="small muted">
                    Confidence:{" "}
                    <strong className="confidence-value mono">{pct}%</strong>
                  </span>
                  <div
                    className="pixel-confidence-meter"
                    role="progressbar"
                    aria-valuenow={pct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={`Confidence ${pct}%`}
                  >
                    {Array.from({ length: 10 }).map((_, idx) => (
                      <span
                        key={idx}
                        className={`pixel-conf-seg ${
                          idx < segmentsFilled
                            ? isPrimary
                              ? "is-filled-purple"
                              : "is-filled-blue"
                            : ""
                        }`}
                      />
                    ))}
                  </div>
                </div>
              </div>

              <h3 className="rca-title">{rc.title}</h3>
              <p className="muted">{rc.description}</p>

              <div className="stack-sm">
                <div className="evidence-section-label">
                  <PixelTerminalIcon size={13} />
                  <span>Supporting Evidence ({rc.evidence.length})</span>
                </div>

                {rc.evidence.map((ev) => (
                  <div key={ev.id} className="evidence-box">
                    <div className="evidence-meta">
                      <span className={`badge ev-${ev.type}`}>{ev.type}</span>
                      <span className="service-chip">{ev.source_service}</span>
                      <span className="small evidence-summary">{ev.summary}</span>
                      <span className="evidence-right-meta">
                        <span className="muted small mono">
                          {new Date(ev.timestamp).toLocaleTimeString()}
                        </span>
                        <button
                          type="button"
                          className="copy-btn"
                          onClick={() => handleCopySnippet(ev.id, ev.snippet)}
                          title="Copy evidence snippet"
                          aria-label="Copy evidence snippet"
                        >
                          {copiedEvidenceId === ev.id ? (
                            <Check size={12} />
                          ) : (
                            <Copy size={12} />
                          )}
                        </button>
                      </span>
                    </div>
                    <pre className="evidence-snippet">{ev.snippet}</pre>
                  </div>
                ))}
              </div>
            </article>
          );
        })}
      </section>

      {/* Evidence-Backed Report */}
      {incident.report && (
        <section id="report" className="glass-card report-card stack">
          <div className="rc-header report-header">
            <h2 className="section-heading">
              <FileText
                size={18}
                className="section-heading-icon"
                aria-hidden="true"
              />
              <span>Incident Report</span>
            </h2>
            <span className="generator-badge mono small">
              Generated by {incident.report.generated_by}
            </span>
          </div>

          <div className="report-grid">
            <div className="report-block">
              <h3 className="report-subheading">Executive Summary</h3>
              <p>{incident.report.summary}</p>
            </div>

            <div className="report-block report-block--impact">
              <h3 className="report-subheading">
                <PixelAlertIcon size={13} />
                <span>Impact</span>
              </h3>
              <p className="muted">{incident.report.impact}</p>
            </div>
          </div>

          <div className="report-section">
            <h3 className="report-subheading">Timeline</h3>
            <ul className="timeline-list">
              {incident.report.timeline.map((item, idx) => (
                <li key={idx} className="timeline-item">
                  <span className="timeline-node" aria-hidden="true" />
                  <span className="timeline-time mono muted small">
                    {new Date(item.timestamp).toLocaleTimeString()}
                  </span>
                  {item.service && (
                    <span className="service-chip">{item.service}</span>
                  )}
                  <span className="timeline-event">{item.event}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className="report-section">
            <h3 className="report-subheading">Recommended Actions</h3>
            <ol className="action-list">
              {incident.report.recommended_actions.map((action, idx) => (
                <li key={idx} className="action-item">
                  <span className="action-step mono">
                    {String(idx + 1).padStart(2, "0")}
                  </span>
                  <span>{action}</span>
                </li>
              ))}
            </ol>
          </div>
        </section>
      )}

      {/* Human-in-the-loop Feedback */}
      <section id="feedback" className="glass-card feedback-card stack">
        <div className="rc-header">
          <h2 className="section-heading">
            <MessageSquare
              size={18}
              className="section-heading-icon"
              aria-hidden="true"
            />
            <span>Root-Cause Feedback</span>
          </h2>
          <span className="muted small mono">HITL VERIFICATION</span>
        </div>

        {!canSubmitFeedback ? (
          <div className="readonly-callout">
            <ShieldAlert size={16} aria-hidden="true" />
            <p className="muted">
              You are signed in as <strong>{user?.role}</strong> (read-only). Sign
              in as an <code>engineer</code> or <code>admin</code> to submit
              feedback.
            </p>
          </div>
        ) : (
          <div className="stack">
            <label className="field">
              <span className="field-label">Target Root Cause</span>
              <select
                value={selectedRootCauseId}
                onChange={(e) => setSelectedRootCauseId(e.target.value)}
              >
                {incident.root_causes.map((rc) => (
                  <option key={rc.id} value={rc.id}>
                    #{rc.rank} — {rc.title} ({rc.service})
                  </option>
                ))}
              </select>
            </label>

            <label className="field">
              <span className="field-label">Notes (optional)</span>
              <textarea
                rows={2}
                placeholder="Add verification notes or alternative findings..."
                value={comment}
                onChange={(e) => setComment(e.target.value)}
              />
            </label>

            <div className="feedback-actions">
              <button
                type="button"
                className="btn btn-success"
                disabled={submitting}
                onClick={() => handleFeedback("correct")}
              >
                <CheckCircle2 size={15} aria-hidden="true" />
                <span>Correct</span>
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={submitting}
                onClick={() => handleFeedback("incorrect")}
              >
                <XCircle size={15} aria-hidden="true" />
                <span>Incorrect</span>
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={submitting}
                onClick={() => handleFeedback("uncertain")}
              >
                <HelpCircle size={15} aria-hidden="true" />
                <span>Uncertain</span>
              </button>
            </div>

            {feedbackNotice && (
              <div className="alert alert-info" role="status">
                {feedbackNotice}
              </div>
            )}
          </div>
        )}

        {incident.feedback.length > 0 && (
          <div className="stack-sm feedback-history">
            <div className="evidence-section-label">
              <span>Feedback History ({incident.feedback.length})</span>
            </div>
            {incident.feedback.map((fb) => (
              <div key={fb.id} className="feedback-item">
                <div className="badges">
                  <span className={`badge fb-${fb.verdict}`}>{fb.verdict}</span>
                  <strong>{fb.username || fb.user_id}</strong>
                  <span className="muted small mono">
                    {new Date(fb.created_at).toLocaleString()}
                  </span>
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
