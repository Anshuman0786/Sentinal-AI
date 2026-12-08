import React, { useEffect, useState } from "react";
import {
  Activity,
  ChevronRight,
  Cpu,
  FileText,
  LogOut,
  Menu,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  ShieldAlert,
  X,
} from "lucide-react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { PixelBackdrop } from "./PixelBackdrop";
import { PixelAlertIcon, PixelTerminalIcon } from "./PixelIcons";
import { PixelLogo } from "./PixelLogo";
import { ThemeToggle } from "./ThemeToggle";

const SIDEBAR_STORAGE_KEY = "sentinel_sidebar_collapsed";

function loadSidebarCollapsed(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

export function Layout({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const [collapsed, setCollapsed] = useState<boolean>(loadSidebarCollapsed);
  const [mobileOpen, setMobileOpen] = useState<boolean>(false);

  const isLoginRoute = location.pathname === "/login" || !user;
  const incidentMatch = location.pathname.match(/^\/incidents\/([^/]+)$/);
  const activeIncidentId = incidentMatch ? decodeURIComponent(incidentMatch[1]) : null;

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next));
      } catch {
        // Ignore storage access errors
      }
      return next;
    });
  };

  const handleLogout = () => {
    logout();
    navigate("/login");
  };

  const scrollToSection = (sectionId: string) => {
    setMobileOpen(false);
    const el = document.getElementById(sectionId);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  if (isLoginRoute) {
    return (
      <div className="app-shell app-shell--auth">
        <PixelBackdrop />
        <header className="auth-topbar">
          <div className="auth-topbar-inner">
            <Link to="/login" className="brand-link" aria-label="SentinelAI Home">
              <PixelLogo size={30} />
            </Link>
            <div className="auth-topbar-right">
              <span className="status-beacon" aria-label="Console status">
                <span className="status-beacon-dot" />
                <span className="status-beacon-text">TERMINAL READY</span>
              </span>
              <ThemeToggle variant="topbar" />
            </div>
          </div>
        </header>
        <main className="auth-main">
          <div key={location.pathname} className="page-transition">
            {children}
          </div>
        </main>
      </div>
    );
  }

  return (
    <div
      className={`app-shell app-shell--workspace ${
        collapsed ? "is-sidebar-collapsed" : ""
      }`}
    >
      <PixelBackdrop />

      {/* Mobile Drawer Backdrop */}
      {mobileOpen && (
        <div
          className="sidebar-backdrop"
          onClick={() => setMobileOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Left Collapsible Sidebar */}
      <aside
        className={`sidebar ${collapsed ? "sidebar--collapsed" : ""} ${
          mobileOpen ? "sidebar--mobile-open" : ""
        }`}
        aria-label="Primary navigation"
      >
        <div className="sidebar-header">
          <Link
            to="/incidents"
            className="brand-link"
            title="SentinelAI Incident Console"
          >
            <PixelLogo size={30} collapsed={collapsed} showTag={!collapsed} />
          </Link>

          <button
            type="button"
            className="icon-btn sidebar-collapse-btn"
            onClick={toggleCollapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
          </button>

          <button
            type="button"
            className="icon-btn sidebar-mobile-close"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation menu"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="sidebar-nav">
          {!collapsed && <div className="sidebar-section-label">CONSOLE</div>}

          <NavLink
            to="/incidents"
            end={!activeIncidentId}
            className={({ isActive }) =>
              `sidebar-link ${isActive || activeIncidentId ? "is-active" : ""}`
            }
            title="Incident Console"
          >
            <span className="sidebar-link-icon" aria-hidden="true">
              <PixelAlertIcon size={16} />
            </span>
            {!collapsed && <span className="sidebar-link-text">Incidents</span>}
            {!collapsed && (
              <span className="sidebar-link-indicator" aria-hidden="true" />
            )}
          </NavLink>

          {activeIncidentId && (
            <div className="sidebar-subnav" aria-label="Incident sections">
              {!collapsed && (
                <div className="sidebar-subnav-header">
                  <PixelTerminalIcon size={13} />
                  <span className="mono">{activeIncidentId}</span>
                </div>
              )}

              <button
                type="button"
                className="sidebar-sublink"
                onClick={() => scrollToSection("overview")}
                title="Incident Overview"
              >
                <Activity size={14} />
                {!collapsed && <span>Overview</span>}
              </button>
              <button
                type="button"
                className="sidebar-sublink"
                onClick={() => scrollToSection("root-causes")}
                title="Ranked Root Causes"
              >
                <Cpu size={14} />
                {!collapsed && <span>Root Causes</span>}
              </button>
              <button
                type="button"
                className="sidebar-sublink"
                onClick={() => scrollToSection("report")}
                title="Incident Report"
              >
                <FileText size={14} />
                {!collapsed && <span>Report</span>}
              </button>
              <button
                type="button"
                className="sidebar-sublink"
                onClick={() => scrollToSection("feedback")}
                title="Root-Cause Feedback"
              >
                <MessageSquare size={14} />
                {!collapsed && <span>Feedback</span>}
              </button>
            </div>
          )}
        </nav>

        <div className="sidebar-bottom">
          {!collapsed && (
            <div className="sidebar-operator-card">
              <div className="sidebar-operator-top">
                <ShieldAlert size={14} className="operator-icon" />
                <span className="sidebar-operator-label">SESSION</span>
              </div>
              <div className="sidebar-operator-name">{user.full_name}</div>
              <div className="sidebar-operator-meta">
                <span className="mono small muted">@{user.username}</span>
                <span className={`role-badge role-${user.role}`}>{user.role}</span>
              </div>
            </div>
          )}

          <div className="sidebar-controls">
            <ThemeToggle variant="sidebar" collapsed={collapsed} />

            <button
              type="button"
              onClick={handleLogout}
              className={`sidebar-signout-btn ${collapsed ? "is-collapsed" : ""}`}
              title="Sign out"
              aria-label="Sign out"
            >
              <LogOut size={16} />
              {!collapsed && <span>Sign out</span>}
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content Shell */}
      <div className="workspace-main">
        <header className="topbar">
          <div className="topbar-inner">
            <div className="topbar-left">
              <button
                type="button"
                className="icon-btn mobile-menu-btn"
                onClick={() => setMobileOpen(true)}
                aria-label="Open navigation menu"
              >
                <Menu size={18} />
              </button>

              <nav className="breadcrumbs" aria-label="Breadcrumb">
                <Link to="/incidents" className="breadcrumb-root">
                  SentinelAI
                </Link>
                <ChevronRight size={14} className="breadcrumb-sep" aria-hidden="true" />
                <Link
                  to="/incidents"
                  className={`breadcrumb-item ${!activeIncidentId ? "is-current" : ""}`}
                >
                  Incidents
                </Link>
                {activeIncidentId && (
                  <>
                    <ChevronRight
                      size={14}
                      className="breadcrumb-sep"
                      aria-hidden="true"
                    />
                    <span className="breadcrumb-item is-current mono">
                      {activeIncidentId}
                    </span>
                  </>
                )}
              </nav>
            </div>

            <div className="topbar-right">
              <div className="user-pill" title={user.full_name}>
                <span className="user-pill-dot" aria-hidden="true" />
                <strong className="user-pill-name">{user.username}</strong>
                <span className={`role-badge role-${user.role}`}>{user.role}</span>
              </div>

              <ThemeToggle variant="topbar" />

              <button
                type="button"
                className="btn btn-secondary btn-compact topbar-signout"
                onClick={handleLogout}
              >
                <LogOut size={14} />
                <span className="btn-label-desktop">Sign out</span>
              </button>
            </div>
          </div>
        </header>

        <main className="main-content">
          <div key={location.pathname} className="page-transition">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
