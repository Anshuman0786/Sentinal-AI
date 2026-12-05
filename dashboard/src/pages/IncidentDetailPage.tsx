import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getIncidentDetail, submitFeedback } from "../api/client";
import { useAuth } from "../context/AuthContext";
import type { FeedbackVerdict, IncidentDetail } from "../types";

export function IncidentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { user } = useAuth();

  const [incident, setIncident] = useState<IncidentDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedRootCauseId, setSelectedRootCauseId] = useState<string>("");
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedbackNotice, setFeedbackNotice] = useState<string | null>(null);

  const loadIncident = useCallback(async () => {
    if (!id) return;
    setLoading(true);
    try {
      const data = await getIncidentDetail(id);
      setIncident(data);
      if (data.root_causes.length > 0 && !selectedRootCauseId) {
        setSelectedRootCauseId(data.root_causes[0].id);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load incident");
    } finally {
      setLoading(false);
    }
  }, [id, selectedRootCauseId]);

  useEffect(() => {
    loadIncident();
  }, [loadIncident]);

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

  if (loading) {
    return <div className="card muted">Loading incident details...</div>;
  }

  if (error || !incident) {
    return (
      <div className="stack">
        <Link to="/incidents" className="back-link">
          &larr; Back to Incidents
        </Link>
        <div className="alert alert-error">
          {error || "Incident not found"}
        </div>
      </div>
    );
  }

  return (
    <div className="stack-lg">
      <div>
        <Link to="/incidents" className="back-link">
          &larr; Back to Incidents
        </Link>
      </div>

      {/* Incident Overview */}
      <section className="card stack">
        <div className="incident-card-top">
          <div className="badges">
            <span className={`badge sev-${incident.severity}`}>
              {incident.severity}
            </span>
            <span className={`badge status-${incident.status}`}>
              {incident.status}
            </span>
            <span className="mono muted small">{incident.id}</span>
          </div>
          <span className="muted small">
            Started {new Date(incident.started_at).toLocaleString()}
          </span>
        </div>

        <h1>{incident.title}</h1>
        <p>{incident.summary}</p>

        <div className="service-chips">
          {incident.affected_services.map((svc) => (
            <span key={svc} className="service-chip">
              {svc}
            </span>
          ))}
        </div>
      </section>

      {/* Ranked Root Causes & Evidence */}
      <section className="stack">
        <h2>Ranked Root Causes</h2>
        {incident.root_causes.map((rc) => (
          <div key={rc.id} className="card stack">
            <div className="rc-header">
              <div className="badges">
                <span className="rank-pill">Rank #{rc.rank}</span>
                <span className="service-chip">{rc.service}</span>
                <span className="badge category-badge">{rc.category}</span>
              </div>
              <div className="confidence-wrap">
                <span className="small muted">
                  Confidence: <strong>{Math.round(rc.confidence * 100)}%</strong>
                </span>
                <div className="confidence-bar">
                  <div
                    className="confidence-fill"
                    style={{ width: `${Math.round(rc.confidence * 100)}%` }}
                  />
                </div>
              </div>
            </div>

            <h3>{rc.title}</h3>
            <p className="muted">{rc.description}</p>

            <div className="stack-sm">
              <div className="small muted strong-label">
                Supporting Evidence ({rc.evidence.length})
              </div>
              {rc.evidence.map((ev) => (
                <div key={ev.id} className="evidence-box">
                  <div className="evidence-meta">
                    <span className={`badge ev-${ev.type}`}>{ev.type}</span>
                    <span className="service-chip">{ev.source_service}</span>
                    <span className="small">{ev.summary}</span>
                    <span className="muted small mono">
                      {new Date(ev.timestamp).toLocaleTimeString()}
                    </span>
                  </div>
                  <pre className="evidence-snippet">{ev.snippet}</pre>
                </div>
              ))}
            </div>
          </div>
        ))}
      </section>

      {/* Evidence-Backed Report */}
      {incident.report && (
        <section className="card stack">
          <div className="rc-header">
            <h2>Incident Report</h2>
            <span className="mono muted small">
              Generated by {incident.report.generated_by}
            </span>
          </div>

          <div>
            <h3>Executive Summary</h3>
            <p>{incident.report.summary}</p>
          </div>

          <div>
            <h3>Impact</h3>
            <p className="muted">{incident.report.impact}</p>
          </div>

          <div>
            <h3>Timeline</h3>
            <ul className="timeline-list">
              {incident.report.timeline.map((item, idx) => (
                <li key={idx}>
                  <span className="mono muted small">
                    {new Date(item.timestamp).toLocaleTimeString()}
                  </span>
                  {item.service && (
                    <span className="service-chip">{item.service}</span>
                  )}
                  <span>{item.event}</span>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <h3>Recommended Actions</h3>
            <ul className="action-list">
              {incident.report.recommended_actions.map((action, idx) => (
                <li key={idx}>{action}</li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {/* Human-in-the-loop Feedback */}
      <section className="card stack">
        <h2>Root-Cause Feedback</h2>
        {!canSubmitFeedback ? (
          <p className="muted">
            You are signed in as <strong>{user?.role}</strong> (read-only). Sign
            in as an <code>engineer</code> or <code>admin</code> to submit
            feedback.
          </p>
        ) : (
          <div className="stack">
            <label className="field">
              <span>Target Root Cause</span>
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
              <span>Notes (optional)</span>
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
                Correct
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={submitting}
                onClick={() => handleFeedback("incorrect")}
              >
                Incorrect
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={submitting}
                onClick={() => handleFeedback("uncertain")}
              >
                Uncertain
              </button>
            </div>

            {feedbackNotice && (
              <div className="alert alert-info">{feedbackNotice}</div>
            )}
          </div>
        )}

        {incident.feedback.length > 0 && (
          <div className="stack-sm">
            <div className="small muted strong-label">
              Feedback History ({incident.feedback.length})
            </div>
            {incident.feedback.map((fb) => (
              <div key={fb.id} className="feedback-item">
                <div className="badges">
                  <span className={`badge fb-${fb.verdict}`}>{fb.verdict}</span>
                  <strong>{fb.username || fb.user_id}</strong>
                  <span className="muted small">
                    {new Date(fb.created_at).toLocaleString()}
                  </span>
                </div>
                {fb.comment && <p className="small">{fb.comment}</p>}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
