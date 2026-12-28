import { Fragment, useCallback, useState } from "react";
import { BellOff } from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../../api/http";
import { PixelAlertIcon } from "../../components/PixelIcons";
import { ExpandButton, JsonBlock, ServiceLink, ServiceSelect, useUrlFilters } from "../../components/telemetry";
import { DataState, ErrorAlert, Field, Modal, NoEnvironment, PageHeader, Pagination, SeverityBadge, TimeControls } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useAction, useApi } from "../../hooks/useApi";
import { DETECTOR_LABELS, formatDateTime, formatDuration, KIND_LABELS, signalLabel, signalValue } from "../../lib/format";
import type { Anomaly, Paged } from "../../types";

const LIMIT = 50;
const MAX_MUTE_HOURS = 24 * 30;

function FalsePositiveModal({ anomaly, path, onClose, onDone }: { anomaly: Anomaly; path: string; onClose: () => void; onDone: () => void }) {
  const [hours, setHours] = useState("24");
  const [note, setNote] = useState("");
  const muteHours = Number(hours);
  const valid = hours.trim() !== "" && Number.isInteger(muteHours) && muteHours >= 0 && muteHours <= MAX_MUTE_HOURS;
  const submit = useAction(() => api.post<Anomaly>(`${path}/anomalies/${anomaly.id}/false-positive`, { mute_hours: muteHours, note: note.trim() }));

  return (
    <Modal
      title="Mark as false positive"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!valid || submit.pending}
            onClick={async () => {
              if (await submit.run()) onDone();
            }}
          >
            {submit.pending ? "Saving..." : "Mark false positive"}
          </button>
        </>
      }
    >
      <p>
        This closes the <strong>{signalLabel(anomaly.signal)}</strong> anomaly on <strong>{anomaly.service}</strong> and mutes the same signal for the chosen time.
        {anomaly.incident_id ? " Its incident is re-ranked without this signal." : ""}
      </p>
      <Field label="Mute duration (hours)" hint={`0 to ${MAX_MUTE_HOURS} hours. 0 closes the anomaly without muting.`}>
        <input type="number" min={0} max={MAX_MUTE_HOURS} step={1} value={hours} onChange={(e) => setHours(e.target.value)} aria-invalid={!valid} />
      </Field>
      <Field label="Note (optional)" hint="Why this is not a real problem. Stored with the anomaly.">
        <textarea rows={3} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      {submit.error && <ErrorAlert message={submit.error} />}
    </Modal>
  );
}

function anomalyDuration(a: Anomaly): string {
  const end = a.ended_at ? new Date(a.ended_at).getTime() : new Date(a.last_seen_at).getTime();
  const text = formatDuration(Math.max(0, end - new Date(a.started_at).getTime()));
  return a.ended_at ? text : `${text}, ongoing`;
}

export default function AnomaliesPage() {
  const { envPath, env, project, refreshMs, can } = useWorkspace();
  const filters = useUrlFilters();
  const status = filters.get("status");
  const kind = filters.get("kind");
  const service = filters.get("service");
  const detector = filters.get("detector");
  const offset = Math.max(0, Number(filters.get("offset")) || 0);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [marking, setMarking] = useState<Anomaly | null>(null);
  // Auto-refresh waits while the dialog is open so the row being marked cannot change underneath it.
  const { data, error, loading, refreshing, reload } = useApi<Paged<Anomaly>>(
    envPath ? `${envPath}/anomalies` : null,
    { status, kind, service, detector, limit: LIMIT, offset },
    marking ? 0 : refreshMs
  );
  // Stable identity: the modal re-runs its focus handling whenever onClose changes.
  const closeModal = useCallback(() => setMarking(null), []);

  if (!envPath) return <NoEnvironment />;
  const canMark = can("developer");
  const filtered = Boolean(status || kind || service || detector);
  const setFilter = (changes: Record<string, string>) => filters.set({ ...changes, offset: "" });
  const toggle = (id: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const columns = canMark ? 12 : 11;

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project?.name ?? ""} / ${env?.name ?? ""}`.toUpperCase()}
        title="Anomalies"
        description="Every deviation the detectors have flagged in this environment, newest first, including ones marked as false positives."
        icon={<PixelAlertIcon size={14} />}
        actions={<TimeControls onRefresh={reload} refreshing={refreshing} />}
      />

      <div className="filters" role="search">
        <select value={status} onChange={(e) => setFilter({ status: e.target.value })} aria-label="Status">
          <option value="">Any status</option>
          <option value="open">Open</option>
          <option value="closed">Closed</option>
        </select>
        <select value={kind} onChange={(e) => setFilter({ kind: e.target.value })} aria-label="Type">
          <option value="">Any type</option>
          {Object.entries(KIND_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <ServiceSelect value={service} onChange={(value) => setFilter({ service: value })} />
        <select value={detector} onChange={(e) => setFilter({ detector: e.target.value })} aria-label="Detector">
          <option value="">Any detector</option>
          {Object.entries(DETECTOR_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        {filtered && (
          <button type="button" className="btn btn-secondary btn-compact" onClick={() => setFilter({ status: "", kind: "", service: "", detector: "" })}>
            Clear filters
          </button>
        )}
      </div>
      <p className="muted small">The time range does not apply here: this list covers the full anomaly history.</p>

      <DataState
        loading={loading}
        error={error}
        onRetry={reload}
        loadingLabel="LOADING ANOMALIES..."
        empty={data !== null && data.items.length === 0}
        emptyTitle={filtered ? "No anomalies match these filters" : "No anomalies detected"}
        emptyBody={
          filtered
            ? "Change or clear the filters to see other anomalies."
            : "The detectors have not flagged anything in this environment. Anomalies appear here once a signal deviates from its baseline for several consecutive buckets."
        }
      >
        {data && (
          <>
            <div className="glass-card table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th aria-label="Details" />
                    <th>Started</th>
                    <th>Service</th>
                    <th>Signal</th>
                    <th>Type</th>
                    <th>Detector</th>
                    <th>Model version</th>
                    <th>Severity</th>
                    <th className="num">Value / baseline</th>
                    <th>Duration</th>
                    <th>State</th>
                    {canMark && <th>Action</th>}
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((a) => (
                    <Fragment key={a.id}>
                      <tr>
                        <td>
                          <ExpandButton open={open.has(a.id)} onToggle={() => toggle(a.id)} label="anomaly details" />
                        </td>
                        <td className="mono small cell-nowrap">{formatDateTime(a.started_at)}</td>
                        <td>
                          <ServiceLink name={a.service} />
                        </td>
                        <td>{signalLabel(a.signal)}</td>
                        <td className="small">{KIND_LABELS[a.kind] ?? a.kind}</td>
                        <td className="small">{DETECTOR_LABELS[a.detector] ?? a.detector}</td>
                        <td className="mono small">{a.model_version || "—"}</td>
                        <td>
                          <SeverityBadge severity={a.severity} />
                        </td>
                        <td className="num">
                          {signalValue(a.signal, a.value)} <span className="muted">/ {signalValue(a.signal, a.baseline)}</span>
                        </td>
                        <td className="mono small cell-nowrap">{anomalyDuration(a)}</td>
                        <td className="small">
                          <span className={`badge ${a.status === "open" ? "status-open" : "badge-neutral"}`}>{a.suppressed ? "False positive" : a.status}</span>
                          {a.incident_id && (
                            <>
                              {" "}
                              <Link to={`/app/incidents/${a.incident_id}`}>Incident</Link>
                            </>
                          )}
                        </td>
                        {canMark && (
                          <td>
                            {a.suppressed ? (
                              <span className="muted small">Marked</span>
                            ) : (
                              <button type="button" className="btn btn-secondary btn-compact" onClick={() => setMarking(a)}>
                                <BellOff size={13} aria-hidden="true" />
                                <span>Mark false positive</span>
                              </button>
                            )}
                          </td>
                        )}
                      </tr>
                      {open.has(a.id) && (
                        <tr className="row-detail">
                          <td colSpan={columns}>
                            <div className="stack">
                              <dl className="key-value">
                                <dt>Score</dt>
                                <dd>{a.score}</dd>
                                <dt>Deviation</dt>
                                <dd>{a.deviation ?? "—"}</dd>
                                <dt>Last seen</dt>
                                <dd>{formatDateTime(a.last_seen_at)}</dd>
                                <dt>Ended</dt>
                                <dd>{a.ended_at ? formatDateTime(a.ended_at) : "Still open"}</dd>
                              </dl>
                              <JsonBlock value={a.details} emptyLabel="The detector recorded no extra details for this anomaly." />
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={(next) => filters.set({ offset: next ? String(next) : "" })} />
          </>
        )}
      </DataState>

      {marking && (
        <FalsePositiveModal
          anomaly={marking}
          path={envPath}
          onClose={closeModal}
          onDone={() => {
            setMarking(null);
            reload();
          }}
        />
      )}
    </div>
  );
}
