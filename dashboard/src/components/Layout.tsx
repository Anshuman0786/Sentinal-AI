import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

export function Layout({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate("/login");
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/incidents" className="brand">
            <span className="brand-dot" />
            <span>SentinelAI</span>
            <span className="brand-tag">AIOps</span>
          </Link>

          {user && (
            <div className="topbar-right">
              <span className="user-pill">
                <strong>{user.username}</strong>
                <span className={`role-badge role-${user.role}`}>
                  {user.role}
                </span>
              </span>
              <button className="btn btn-secondary" onClick={handleLogout}>
                Sign out
              </button>
            </div>
          )}
        </div>
      </header>
      <main className="main-content">{children}</main>
    </div>
  );
}
