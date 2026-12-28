/** Shared building blocks for application pages. */
import React, { useEffect, useId, useRef, useState } from "react";
import { AlertTriangle, Check, ChevronLeft, ChevronRight, Copy, Inbox, RefreshCw, X } from "lucide-react";
import { REFRESH_OPTIONS, TIME_RANGES, useWorkspace } from "../context/WorkspaceContext";
import type { Health, IncidentStatus, Severity } from "../types";
import { PixelLoader } from "./PixelLoader";

export function PageHeader({
  kicker,
  title,
  description,
  icon,
  actions,
}: {
  kicker: string;
  title: string;
  description?: string;
  icon?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <div className="page-header glass-card page-header-card">
      <div className="page-title-block">
        <div className="page-kicker">
          {icon}
          <span>{kicker}</span>
        </div>
        <h1 className="page-title">{title}</h1>
        {description && <p className="muted">{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

export function ErrorAlert({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="alert alert-error" role="alert">
      <AlertTriangle size={16} className="alert-icon" aria-hidden="true" />
      <span>{message}</span>
      {onRetry && (
        <button type="button" className="btn btn-secondary btn-compact alert-action" onClick={onRetry}>
          <RefreshCw size={13} aria-hidden="true" />
          <span>Retry</span>
        </button>
      )}
    </div>
  );
}

export function EmptyState({ title, children, action }: { title: string; children?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="glass-card empty-state">
      <Inbox size={22} className="empty-state-icon" aria-hidden="true" />
      <h3 className="empty-state-title">{title}</h3>
      {children && <div className="muted empty-state-body">{children}</div>}
      {action}
    </div>
  );
}

/** Renders loading, error or empty placeholders, otherwise the children. */
export function DataState({
  loading,
  error,
  empty,
  emptyTitle = "Nothing to show yet",
  emptyBody,
  emptyAction,
  onRetry,
  loadingLabel = "LOADING...",
  children,
}: {
  loading: boolean;
  error: string | null;
  empty?: boolean;
  emptyTitle?: string;
  emptyBody?: React.ReactNode;
  emptyAction?: React.ReactNode;
  onRetry?: () => void;
  loadingLabel?: string;
  children: React.ReactNode;
}) {
  if (loading) return <PixelLoader label={loadingLabel} />;
  if (error) return <ErrorAlert message={error} onRetry={onRetry} />;
  if (empty) return <EmptyState title={emptyTitle} action={emptyAction}>{emptyBody}</EmptyState>;
  return <>{children}</>;
}

export function SeverityBadge({ severity }: { severity: Severity | string }) {
  return <span className={`badge sev-${severity}`}>{severity}</span>;
}

export function StatusBadge({ status }: { status: IncidentStatus | string }) {
  return <span className={`badge status-${status}`}>{status}</span>;
}

const HEALTH_LABEL: Record<string, string> = { healthy: "Healthy", degraded: "Degraded", failing: "Failing", no_data: "No data", unknown: "Not observed" };

export function HealthBadge({ health }: { health: Health | string }) {
  return (
    <span className={`badge health-${health}`}>
      <span className="health-dot" aria-hidden="true" />
      {HEALTH_LABEL[health] ?? health}
    </span>
  );
}

export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard is unavailable in insecure contexts; the text stays selectable.
    }
  };
  return (
    <button type="button" className="copy-btn" onClick={copy} title={label} aria-label={copied ? "Copied" : label}>
      {copied ? <Check size={12} /> : <Copy size={12} />}
    </button>
  );
}

export function CodeBlock({ code, label }: { code: string; label?: string }) {
  return (
    <div className="code-block">
      <div className="code-block-bar">
        <span className="code-block-label">{label ?? "SHELL"}</span>
        <CopyButton value={code} label="Copy to clipboard" />
      </div>
      <pre className="evidence-snippet code-block-pre">{code}</pre>
    </div>
  );
}

export function Pagination({ total, limit, offset, onChange }: { total: number; limit: number; offset: number; onChange: (offset: number) => void }) {
  if (total <= limit) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.ceil(total / limit);
  return (
    <nav className="pagination" aria-label="Pagination">
      <button type="button" className="btn btn-secondary btn-compact" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        <ChevronLeft size={14} aria-hidden="true" />
        <span>Previous</span>
      </button>
      <span className="mono small muted">
        Page {page} of {pages} · {total.toLocaleString()} total
      </span>
      <button type="button" className="btn btn-secondary btn-compact" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>
        <span>Next</span>
        <ChevronRight size={14} aria-hidden="true" />
      </button>
    </nav>
  );
}

/** Time-range and auto-refresh controls bound to the workspace. */
export function TimeControls({ onRefresh, refreshing }: { onRefresh?: () => void; refreshing?: boolean }) {
  const { minutes, setMinutes, refreshMs, setRefreshMs } = useWorkspace();
  return (
    <div className="filters">
      <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="Time range">
        {TIME_RANGES.map((r) => (
          <option key={r.minutes} value={r.minutes}>
            {r.label}
          </option>
        ))}
      </select>
      <select value={refreshMs} onChange={(e) => setRefreshMs(Number(e.target.value))} aria-label="Auto-refresh interval">
        {REFRESH_OPTIONS.map((r) => (
          <option key={r.ms} value={r.ms}>
            Refresh: {r.label}
          </option>
        ))}
      </select>
      {onRefresh && (
        <button type="button" className="btn btn-secondary btn-compact" onClick={onRefresh} aria-label="Refresh now" title="Refresh now">
          <RefreshCw size={13} className={refreshing ? "spin" : ""} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

export function Modal({ title, onClose, children, footer }: { title: string; onClose: () => void; children: React.ReactNode; footer?: React.ReactNode }) {
  const titleId = useId();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="glass-card modal" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} ref={ref}>
        <div className="modal-header">
          <h2 className="section-heading" id={titleId}>
            {title}
          </h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close dialog">
            <X size={16} />
          </button>
        </div>
        <div className="stack">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

export function ConfirmButton({
  label,
  confirmLabel = "Confirm",
  message,
  onConfirm,
  className = "btn btn-danger btn-compact",
  disabled,
  icon,
}: {
  label: string;
  confirmLabel?: string;
  message: string;
  onConfirm: () => void | Promise<void>;
  className?: string;
  disabled?: boolean;
  icon?: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <>
      <button type="button" className={className} disabled={disabled} onClick={() => setOpen(true)}>
        {icon}
        <span>{label}</span>
      </button>
      {open && (
        <Modal
          title={label}
          onClose={() => setOpen(false)}
          footer={
            <>
              <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await onConfirm();
                    setOpen(false);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {confirmLabel}
              </button>
            </>
          }
        >
          <p>{message}</p>
        </Modal>
      )}
    </>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint muted small">{hint}</span>}
    </label>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange, label }: { tabs: Array<{ id: T; label: string; count?: number }>; value: T; onChange: (id: T) => void; label: string }) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {tabs.map((tab) => (
        <button key={tab.id} type="button" role="tab" aria-selected={value === tab.id} className={`tab ${value === tab.id ? "is-active" : ""}`} onClick={() => onChange(tab.id)}>
          <span>{tab.label}</span>
          {tab.count !== undefined && <span className="count-pill mono">{tab.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Kpi({ label, value, meta, tone = "purple", icon }: { label: string; value: React.ReactNode; meta?: React.ReactNode; tone?: "purple" | "blue" | "critical" | "success"; icon?: React.ReactNode }) {
  return (
    <div className={`glass-card kpi-card kpi-card--${tone}`}>
      <div className="kpi-top">
        <span className="kpi-label">{label}</span>
        {icon}
      </div>
      <div className="kpi-value">{value}</div>
      {meta && <div className="kpi-meta muted small">{meta}</div>}
    </div>
  );
}

/** Shown on environment-scoped pages when the workspace has nothing selected yet. */
export function NoEnvironment() {
  const { projects, projectsLoading } = useWorkspace();
  if (projectsLoading) return <PixelLoader label="LOADING WORKSPACE..." />;
  return (
    <EmptyState
      title={projects.length ? "Select an environment" : "No projects yet"}
      action={
        <a className="btn btn-primary" href="/app/integrations">
          {projects.length ? "Open integrations" : "Create your first project"}
        </a>
      }
    >
      {projects.length ? "Choose a project and environment in the top bar." : "Create a project to get an ingestion key and connect your application."}
    </EmptyState>
  );
}
