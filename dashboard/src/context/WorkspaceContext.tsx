import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useApi } from "../hooks/useApi";
import type { Environment, MembershipInfo, Project, Role } from "../types";
import { useAuth } from "./AuthContext";

export const TIME_RANGES = [
  { minutes: 15, label: "Last 15 min" },
  { minutes: 60, label: "Last hour" },
  { minutes: 360, label: "Last 6 hours" },
  { minutes: 1440, label: "Last 24 hours" },
  { minutes: 10080, label: "Last 7 days" },
];
export const REFRESH_OPTIONS = [
  { ms: 0, label: "Off" },
  { ms: 10_000, label: "10s" },
  { ms: 30_000, label: "30s" },
  { ms: 60_000, label: "1m" },
];
const ROLE_RANK: Record<Role, number> = { viewer: 0, developer: 1, admin: 2, owner: 3 };

interface WorkspaceValue {
  org: MembershipInfo | null;
  orgs: MembershipInfo[];
  setOrg: (orgId: string) => void;
  projects: Project[];
  projectsLoading: boolean;
  projectsError: string | null;
  reloadProjects: () => void;
  project: Project | null;
  setProject: (projectId: string) => void;
  env: Environment | null;
  setEnv: (envId: string) => void;
  /** `/orgs/{id}` or null when the user belongs to no organization. */
  orgPath: string | null;
  /** `/orgs/{id}/envs/{id}` or null until an environment is selected. */
  envPath: string | null;
  minutes: number;
  setMinutes: (minutes: number) => void;
  refreshMs: number;
  setRefreshMs: (ms: number) => void;
  can: (minimum: Role) => boolean;
}

const WorkspaceContext = createContext<WorkspaceValue | undefined>(undefined);

function stored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function store(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage may be unavailable; selection then lasts for this page only.
  }
}

export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const { memberships } = useAuth();
  const [orgId, setOrgId] = useState<string | null>(() => stored("sentinel_org"));
  const [projectId, setProjectId] = useState<string | null>(() => stored("sentinel_project"));
  const [envId, setEnvId] = useState<string | null>(() => stored("sentinel_env"));
  const [minutes, setMinutesState] = useState<number>(() => Number(stored("sentinel_range")) || 60);
  const [refreshMs, setRefreshState] = useState<number>(() => Number(stored("sentinel_refresh") ?? 30_000));

  const org = useMemo(() => memberships.find((m) => m.org_id === orgId) ?? memberships[0] ?? null, [memberships, orgId]);
  const orgPath = org ? `/orgs/${org.org_id}` : null;
  const projectsQuery = useApi<Project[]>(orgPath ? `${orgPath}/projects` : null);
  const projects = projectsQuery.data ?? [];
  const project = useMemo(() => projects.find((p) => p.id === projectId) ?? projects[0] ?? null, [projects, projectId]);
  const env = useMemo(() => {
    if (!project) return null;
    // Prefer the remembered environment, then one that is receiving data, then the first.
    return project.environments.find((e) => e.id === envId) ?? project.environments.find((e) => e.connected) ?? project.environments[0] ?? null;
  }, [project, envId]);

  useEffect(() => {
    if (org) store("sentinel_org", org.org_id);
  }, [org]);

  const setOrg = useCallback((id: string) => {
    setOrgId(id);
    setProjectId(null);
    setEnvId(null);
  }, []);
  const setProject = useCallback((id: string) => {
    setProjectId(id);
    setEnvId(null);
    store("sentinel_project", id);
  }, []);
  const setEnv = useCallback((id: string) => {
    setEnvId(id);
    store("sentinel_env", id);
  }, []);
  const setMinutes = useCallback((value: number) => {
    setMinutesState(value);
    store("sentinel_range", String(value));
  }, []);
  const setRefreshMs = useCallback((value: number) => {
    setRefreshState(value);
    store("sentinel_refresh", String(value));
  }, []);

  const value: WorkspaceValue = {
    org,
    orgs: memberships,
    setOrg,
    projects,
    projectsLoading: projectsQuery.loading,
    projectsError: projectsQuery.error,
    reloadProjects: projectsQuery.reload,
    project,
    setProject,
    env,
    setEnv,
    orgPath,
    envPath: orgPath && env ? `${orgPath}/envs/${env.id}` : null,
    minutes,
    setMinutes,
    refreshMs,
    setRefreshMs,
    can: (minimum) => (org ? ROLE_RANK[org.role] >= ROLE_RANK[minimum] : false),
  };
  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useWorkspace(): WorkspaceValue {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) throw new Error("useWorkspace must be used inside WorkspaceProvider");
  return ctx;
}
