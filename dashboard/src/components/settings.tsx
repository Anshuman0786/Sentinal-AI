/** Building blocks shared by the configuration, team and account pages. */
import React, { useCallback } from "react";
import { AlertTriangle } from "lucide-react";
import { Link } from "react-router-dom";
import { useWorkspace } from "../context/WorkspaceContext";
import { useAction } from "../hooks/useApi";
import type { Role, Severity } from "../types";
import { PixelLoader } from "./PixelLoader";
import { CopyButton, EmptyState, ErrorAlert, Modal } from "./ui";

export const SEVERITIES: Severity[] = ["low", "medium", "high", "critical"];
export const ROLES: Role[] = ["viewer", "developer", "admin", "owner"];

/**
 * Run mutations with shared pending and error state, then call `onSuccess`
 * (usually a reload). Resolves to `true` when the request succeeded.
 */
export function useMutation(onSuccess?: () => void) {
  const runner = useCallback(async (fn: () => Promise<unknown>) => {
    await fn();
    return true;
  }, []);
  const { run, pending, error, clearError } = useAction(runner);
  const mutate = async (fn: () => Promise<unknown>): Promise<boolean> => {
    const ok = (await run(fn)) === true;
    if (ok) onSuccess?.();
    return ok;
  };
  return { mutate, pending, error, clearError };
}

/** Shown when the signed-in user is not a member of any organization. */
export function NoOrganization() {
  return (
    <EmptyState
      title="No organization"
      action={
        <Link to="/app/account" className="btn btn-secondary">
          Open account
        </Link>
      }
    >
      Your account is not a member of an organization. Ask an organization admin to send you an invitation.
    </EmptyState>
  );
}

/** Shown on project-scoped pages while projects load or when none exists. */
export function NoProject() {
  const { projectsLoading, projectsError, reloadProjects, can } = useWorkspace();
  if (projectsLoading) return <PixelLoader label="LOADING PROJECTS..." />;
  if (projectsError) return <ErrorAlert message={projectsError} onRetry={reloadProjects} />;
  return (
    <EmptyState
      title="No project selected"
      action={
        <Link to="/app/settings" className="btn btn-primary">
          Open organization settings
        </Link>
      }
    >
      {can("developer")
        ? "This organization has no projects yet. Create one in organization settings, then return here."
        : "This organization has no projects yet. Ask a developer or admin to create one."}
    </EmptyState>
  );
}

/** Explains why the current role cannot use a page or control. */
export function RoleNotice({ needs, children }: { needs: Role; children: React.ReactNode }) {
  const { org } = useWorkspace();
  return (
    <div className="notice" role="note">
      {children} This requires the <RoleBadge role={needs} /> role or higher; your role is <RoleBadge role={org?.role ?? "viewer"} />.
    </div>
  );
}

export function RoleBadge({ role }: { role: Role | string }) {
  return <span className={`role-badge role-${role}`}>{role}</span>;
}

export function Section({ title, actions, children }: { title: string; actions?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="stack" aria-label={title}>
      <div className="section-heading-row">
        <h2 className="section-heading">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

/**
 * Displays a credential exactly once. The value lives only in the caller's
 * component state and is dropped when the dialog closes.
 */
export function SecretModal({ title, label, secret, onClose, children }: { title: string; label: string; secret: string; onClose: () => void; children?: React.ReactNode }) {
  return (
    <Modal
      title={title}
      onClose={onClose}
      footer={
        <button type="button" className="btn btn-primary" onClick={onClose}>
          I have saved it
        </button>
      }
    >
      <div className="notice notice--warn" role="alert">
        <AlertTriangle size={14} style={{ verticalAlign: "-2px" }} aria-hidden="true" /> Copy this {label} now. It will not be shown again after you close this dialog.
      </div>
      <div className="secret-box">
        <code className="secret-value" aria-label={label}>
          {secret}
        </code>
        <CopyButton value={secret} label={`Copy ${label}`} />
      </div>
      {children}
    </Modal>
  );
}
