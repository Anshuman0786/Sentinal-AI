import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  Bell,
  BookOpen,
  Boxes,
  Brain,
  ChevronRight,
  CreditCard,
  FileText,
  Gauge,
  History,
  KeyRound,
  LineChart as LineChartIcon,
  LogOut,
  Menu,
  MessageSquare,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Plug,
  Radio,
  ScrollText,
  Send,
  Server,
  Settings,
  ShieldAlert,
  SlidersHorizontal,
  UserRound,
  Users,
  Waypoints,
  X,
} from "lucide-react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/http";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import { useApi } from "../hooks/useApi";
import { formatRelative } from "../lib/format";
import { PixelBackdrop } from "./PixelBackdrop";
import { PixelAlertIcon, PixelChartIcon, PixelNodeIcon } from "./PixelIcons";
import { PixelLogo } from "./PixelLogo";
import { ThemeToggle } from "./ThemeToggle";

const SIDEBAR_STORAGE_KEY = "sentinel_sidebar_collapsed";

interface NavItem {
  to: string;
  label: string;
  icon: React.ReactNode;
  end?: boolean;
  minRole?: "developer" | "admin";
}

const NAV: Array<{ section: string; items: NavItem[] }> = [
  {
    section: "OBSERVE",
    items: [
      { to: "/app", label: "Overview", icon: <PixelChartIcon size={16} />, end: true },
      { to: "/app/services", label: "Services", icon: <Server size={15} /> },
      { to: "/app/map", label: "Dependency map", icon: <Network size={15} /> },
      { to: "/app/live", label: "Live telemetry", icon: <Radio size={15} /> },
      { to: "/app/metrics", label: "Metrics", icon: <LineChartIcon size={15} /> },
      { to: "/app/logs", label: "Logs", icon: <ScrollText size={15} /> },
      { to: "/app/traces", label: "Traces", icon: <Waypoints size={15} /> },
    ],
  },
  {
    section: "INVESTIGATE",
    items: [
      { to: "/app/incidents", label: "Incidents", icon: <PixelAlertIcon size={16} />, end: true },
      { to: "/app/incidents/history", label: "Incident history", icon: <History size={15} /> },
      { to: "/app/anomalies", label: "Anomalies", icon: <Activity size={15} /> },
      { to: "/app/reports", label: "Investigation reports", icon: <FileText size={15} /> },
      { to: "/app/feedback", label: "Feedback", icon: <MessageSquare size={15} /> },
    ],
  },
  {
    section: "CONFIGURE",
    items: [
      { to: "/app/integrations", label: "Integrations", icon: <Plug size={15} /> },
      { to: "/app/keys", label: "API keys", icon: <KeyRound size={15} />, minRole: "developer" },
      { to: "/app/alert-rules", label: "Alert rules", icon: <SlidersHorizontal size={15} /> },
      { to: "/app/notifications", label: "Notifications", icon: <Send size={15} />, minRole: "admin" },
      { to: "/app/runbooks", label: "Runbooks", icon: <BookOpen size={15} /> },
      { to: "/app/models", label: "Models", icon: <Brain size={15} /> },
    ],
  },
  {
    section: "ORGANIZATION",
    items: [
      { to: "/app/team", label: "Team", icon: <Users size={15} /> },
      { to: "/app/usage", label: "Usage & plan", icon: <CreditCard size={15} /> },
      { to: "/app/settings", label: "Settings", icon: <Settings size={15} /> },
      { to: "/app/system", label: "System status", icon: <Gauge size={15} />, minRole: "admin" },
      { to: "/app/account", label: "My account", icon: <UserRound size={15} /> },
    ],
  },
];

function loadCollapsed(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

interface NotificationList {
  unread: number;
  items: Array<{ id: string; title: string; body: string; severity: string | null; incident_id: string | null; read: boolean; created_at: string }>;
}

function NotificationBell() {
  const { orgPath } = useWorkspace();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const { data, reload } = useApi<NotificationList>(orgPath ? `${orgPath}/notifications` : null, { limit: 15 }, 20_000);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const markAllRead = async () => {
    if (!orgPath) return;
    await api.post(`${orgPath}/notifications/read`);
    reload();
  };

  return (
    <div className="notif-btn" ref={ref}>
      <button type="button" className="icon-btn" onClick={() => setOpen((v) => !v)} aria-label={`Notifications${data?.unread ? `, ${data.unread} unread` : ""}`} aria-expanded={open}>
        <Bell size={17} />
        {!!data?.unread && <span className="notif-count">{data.unread > 99 ? "99+" : data.unread}</span>}
      </button>
      {open && (
        <div className="glass-card notif-panel" role="region" aria-label="Notifications">
          <div className="section-heading-row">
            <h2 className="section-heading">Notifications</h2>
            {!!data?.unread && (
              <button type="button" className="link-button small" onClick={markAllRead}>
                Mark all read
              </button>
            )}
          </div>
          {!data || data.items.length === 0 ? (
            <p className="muted small">No notifications. Incidents that match your preferences appear here.</p>
          ) : (
            <div className="stack-sm">
              {data.items.map((n) => (
                <Link key={n.id} to={n.incident_id ? `/app/incidents/${n.incident_id}` : "/app/incidents"} className={`notif-item ${n.read ? "" : "is-unread"}`} onClick={() => setOpen(false)}>
                  <div className="small">
                    <strong>{n.title}</strong>
                  </div>
                  <div className="muted small">{n.body}</div>
                  <div className="muted small mono">{formatRelative(n.created_at)}</div>
                </Link>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function WorkspaceSelectors() {
  const { org, orgs, setOrg, projects, project, setProject, env, setEnv } = useWorkspace();
  return (
    <div className="workspace-selectors">
      {orgs.length > 1 && (
        <>
          <span className="selector-label">ORG</span>
          <select value={org?.org_id ?? ""} onChange={(e) => setOrg(e.target.value)} aria-label="Organization">
            {orgs.map((o) => (
              <option key={o.org_id} value={o.org_id}>
                {o.org_name}
              </option>
            ))}
          </select>
        </>
      )}
      {projects.length > 0 && (
        <>
          <span className="selector-label">PROJECT</span>
          <select value={project?.id ?? ""} onChange={(e) => setProject(e.target.value)} aria-label="Project">
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <span className="selector-label">ENV</span>
          <select value={env?.id ?? ""} onChange={(e) => setEnv(e.target.value)} aria-label="Environment">
            {(project?.environments ?? []).map((e) => (
              <option key={e.id} value={e.id}>
                {e.name}
                {e.connected ? " ●" : ""}
              </option>
            ))}
          </select>
        </>
      )}
    </div>
  );
}

/** Authenticated application shell: sidebar navigation, workspace selectors and page outlet. */
export function AppLayout() {
  const { user, logout } = useAuth();
  const { org, project, can } = useWorkspace();
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState<boolean>(loadCollapsed);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => setMobileOpen(false), [location.pathname]);
  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (e: KeyboardEvent) => e.key === "Escape" && setMobileOpen(false);
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const toggleCollapsed = () =>
    setCollapsed((prev) => {
      try {
        localStorage.setItem(SIDEBAR_STORAGE_KEY, String(!prev));
      } catch {
        // Ignore storage access errors
      }
      return !prev;
    });

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  const current = NAV.flatMap((s) => s.items)
    .filter((i) => (i.end ? location.pathname === i.to : location.pathname.startsWith(i.to)))
    .sort((a, b) => b.to.length - a.to.length)[0];

  return (
    <div className={`app-shell app-shell--workspace ${collapsed ? "is-sidebar-collapsed" : ""}`}>
      <PixelBackdrop />
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>
      {mobileOpen && <div className="sidebar-backdrop" onClick={() => setMobileOpen(false)} aria-hidden="true" />}

      <aside className={`sidebar ${collapsed ? "sidebar--collapsed" : ""} ${mobileOpen ? "sidebar--mobile-open" : ""}`} aria-label="Primary navigation">
        <div className="sidebar-header">
          <Link to="/app" className="brand-link" title="SentinelAI">
            <PixelLogo size={30} collapsed={collapsed} showTag={!collapsed} />
          </Link>
          <button type="button" className="icon-btn sidebar-collapse-btn" onClick={toggleCollapsed} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
            {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
          </button>
          <button type="button" className="icon-btn sidebar-mobile-close" onClick={() => setMobileOpen(false)} aria-label="Close navigation menu">
            <X size={18} />
          </button>
        </div>

        <nav className="sidebar-nav">
          {NAV.map((group) => {
            const items = group.items.filter((item) => !item.minRole || can(item.minRole));
            if (!items.length) return null;
            return (
              <React.Fragment key={group.section}>
                {!collapsed && <div className="sidebar-section-label">{group.section}</div>}
                {items.map((item) => (
                  <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`} title={item.label}>
                    <span className="sidebar-link-icon" aria-hidden="true">
                      {item.icon}
                    </span>
                    {!collapsed && <span className="sidebar-link-text">{item.label}</span>}
                    {!collapsed && <span className="sidebar-link-indicator" aria-hidden="true" />}
                  </NavLink>
                ))}
              </React.Fragment>
            );
          })}
        </nav>

        <div className="sidebar-bottom">
          {!collapsed && user && (
            <div className="sidebar-operator-card">
              <div className="sidebar-operator-top">
                <ShieldAlert size={14} className="operator-icon" />
                <span className="sidebar-operator-label">{org?.org_name ?? "NO ORGANIZATION"}</span>
              </div>
              <div className="sidebar-operator-name">{user.full_name}</div>
              <div className="sidebar-operator-meta">
                <span className="mono small muted">{user.email}</span>
                {org && <span className={`role-badge role-${org.role}`}>{org.role}</span>}
              </div>
            </div>
          )}
          <div className="sidebar-controls">
            <ThemeToggle variant="sidebar" collapsed={collapsed} />
            <button type="button" onClick={handleLogout} className={`sidebar-signout-btn ${collapsed ? "is-collapsed" : ""}`} title="Sign out" aria-label="Sign out">
              <LogOut size={16} />
              {!collapsed && <span>Sign out</span>}
            </button>
          </div>
        </div>
      </aside>

      <div className="workspace-main">
        <header className="topbar">
          <div className="topbar-inner">
            <div className="topbar-left">
              <button type="button" className="icon-btn mobile-menu-btn" onClick={() => setMobileOpen(true)} aria-label="Open navigation menu">
                <Menu size={18} />
              </button>
              <nav className="breadcrumbs" aria-label="Breadcrumb">
                <Link to="/app" className="breadcrumb-root">
                  SentinelAI
                </Link>
                <ChevronRight size={14} className="breadcrumb-sep" aria-hidden="true" />
                <span className="breadcrumb-item is-current">{current?.label ?? "Workspace"}</span>
              </nav>
            </div>
            <div className="topbar-right">
              <WorkspaceSelectors />
              <NotificationBell />
              <ThemeToggle variant="topbar" />
            </div>
          </div>
        </header>

        <main className="main-content" id="main-content">
          {project?.is_demo && (
            <div className="demo-banner" role="note">
              <Boxes size={14} aria-hidden="true" />
              <span>DEMO PROJECT — telemetry comes from the bundled sample services, and faults may be injected on purpose</span>
            </div>
          )}
          <div key={location.pathname} className="page-transition">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}

const PUBLIC_NAV = [
  { to: "/#capabilities", label: "Capabilities" },
  { to: "/#how-it-works", label: "How it works" },
  { to: "/docs", label: "Docs" },
  { to: "/pricing", label: "Plans" },
];

/** Public marketing and authentication shell. */
export function PublicLayout() {
  const { user } = useAuth();
  const location = useLocation();
  return (
    <div className="app-shell app-shell--auth">
      <PixelBackdrop />
      <header className="auth-topbar">
        <div className="auth-topbar-inner">
          <Link to="/" className="brand-link" aria-label="SentinelAI home">
            <PixelLogo size={30} />
          </Link>
          <nav className="public-nav" aria-label="Site">
            {PUBLIC_NAV.map((item) => (
              <a key={item.to} href={item.to} className="public-nav-link">
                {item.label}
              </a>
            ))}
          </nav>
          <div className="auth-topbar-right">
            <ThemeToggle variant="topbar" />
            {user ? (
              <Link to="/app" className="btn btn-primary btn-compact">
                Open console
              </Link>
            ) : (
              <>
                <Link to="/login" className="btn btn-secondary btn-compact">
                  Sign in
                </Link>
                <Link to="/register" className="btn btn-primary btn-compact">
                  Create account
                </Link>
              </>
            )}
          </div>
        </div>
      </header>
      <main className="auth-main" id="main-content">
        <div key={location.pathname} className="page-transition">
          <Outlet />
        </div>
      </main>
      <footer className="public-footer">
        <span className="muted small">SentinelAI — Autonomous AI Reliability &amp; Incident Investigation Platform</span>
        <span className="muted small mono">
          <PixelNodeIcon size={11} /> release candidate · not independently audited
        </span>
      </footer>
    </div>
  );
}
