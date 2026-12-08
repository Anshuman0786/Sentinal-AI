import React, { useState } from "react";
import { AlertTriangle, Eye, EyeOff, KeyRound, Lock, Terminal, User } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { PixelAlertIcon, PixelNodeIcon, PixelTerminalIcon } from "../components/PixelIcons";
import { PixelLoader } from "../components/PixelLoader";
import { PixelLogo } from "../components/PixelLogo";
import { useAuth } from "../context/AuthContext";

const DEMO_ACCOUNTS = [
  { username: "admin", password: "admin123", role: "admin" },
  { username: "engineer", password: "engineer123", role: "engineer" },
  { username: "viewer", password: "viewer123", role: "viewer" },
];

const BOOT_SEQUENCE = [
  { code: "01", label: "INIT", text: "SENTINEL_OS v2.4 // AIOps Reliability Kernel" },
  { code: "02", label: "OTEL", text: "Telemetry pipeline: traces, logs & metrics ready" },
  { code: "03", label: "RANK", text: "Root-cause ranking & evidence synthesis online" },
  { code: "04", label: "AUTH", text: "Awaiting operator credentials for console access" },
];

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();

  const [username, setUsername] = useState("engineer");
  const [password, setPassword] = useState("engineer123");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await login(username, password);
      navigate("/incidents");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-stage">
      <div className="login-grid">
        {/* Left: Retro Terminal Environment Showcase */}
        <section className="glass-card terminal-showcase" aria-label="SentinelAI terminal environment">
          <div className="terminal-chrome">
            <div className="terminal-dots" aria-hidden="true">
              <span className="term-px term-px--purple" />
              <span className="term-px term-px--blue" />
              <span className="term-px term-px--muted" />
            </div>
            <span className="terminal-title mono">
              sentinel://auth-gateway --tty0
            </span>
            <span className="terminal-badge">8-BIT // GLASS</span>
          </div>

          <div className="terminal-hero">
            <div className="terminal-hero-tag">
              <PixelTerminalIcon size={14} />
              <span>AUTONOMOUS INCIDENT INTELLIGENCE</span>
            </div>
            <h1 className="terminal-hero-heading">
              Diagnose cascading failures at terminal speed.
            </h1>
            <p className="terminal-hero-copy">
              Inspect telemetry anomalies, ranked root-cause hypotheses, and
              evidence-backed incident reports from a unified reliability console.
            </p>
          </div>

          <div className="terminal-screen" role="presentation">
            {BOOT_SEQUENCE.map((line, index) => (
              <div
                key={line.code}
                className="terminal-line"
                style={{ animationDelay: `${index * 110}ms` }}
              >
                <span className="terminal-line-idx mono">[{line.code}]</span>
                <span className="terminal-line-tag">{line.label}</span>
                <span className="terminal-line-text mono">{line.text}</span>
              </div>
            ))}
            <div className="terminal-prompt mono">
              <span className="terminal-prompt-sig">sentinel@ops:~$</span>
              <span className="terminal-prompt-cmd">connect --session-auth</span>
              <span className="pixel-cursor-blink" aria-hidden="true" />
            </div>
          </div>

          <div className="terminal-capabilities">
            <div className="capability-pill">
              <PixelAlertIcon size={14} />
              <span>Anomaly Grouping</span>
            </div>
            <div className="capability-pill">
              <PixelNodeIcon size={14} />
              <span>Service Evidence</span>
            </div>
            <div className="capability-pill">
              <Terminal size={14} />
              <span>HITL Feedback</span>
            </div>
          </div>
        </section>

        {/* Right: Glassmorphic Login Form */}
        <section className="glass-card login-card" aria-label="Sign in form">
          <div className="pixel-corner pixel-corner--tl" aria-hidden="true" />
          <div className="pixel-corner pixel-corner--tr" aria-hidden="true" />
          <div className="pixel-corner pixel-corner--bl" aria-hidden="true" />
          <div className="pixel-corner pixel-corner--br" aria-hidden="true" />

          <div className="login-card-header">
            <PixelLogo size={44} collapsed animated showTag={false} />
            <div>
              <div className="login-kicker">OPERATOR ACCESS</div>
              <h2 className="login-title">Sign in to SentinelAI</h2>
            </div>
          </div>

          <p className="muted login-subtitle">
            Authenticate to inspect active incidents, ranked root causes, and
            diagnostic reports.
          </p>

          {error && (
            <div className="alert alert-error" role="alert">
              <AlertTriangle size={16} className="alert-icon" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="stack">
            <label className="field">
              <span className="field-label">
                <User size={13} aria-hidden="true" />
                <span>Username</span>
              </span>
              <div className="input-wrap">
                <input
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                  autoFocus
                  autoComplete="username"
                  placeholder="Enter username"
                />
              </div>
            </label>

            <label className="field">
              <span className="field-label">
                <Lock size={13} aria-hidden="true" />
                <span>Password</span>
              </span>
              <div className="input-wrap input-wrap--password">
                <input
                  type={showPassword ? "text" : "password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  autoComplete="current-password"
                  placeholder="Enter password"
                />
                <button
                  type="button"
                  className="input-eye-btn"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  title={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <button
              type="submit"
              className="btn btn-primary btn-auth"
              disabled={loading}
            >
              {loading ? (
                <PixelLoader compact label="AUTHENTICATING..." />
              ) : (
                <>
                  <KeyRound size={16} aria-hidden="true" />
                  <span>Sign in to Console</span>
                </>
              )}
            </button>
          </form>

          <div className="demo-accounts">
            <div className="demo-accounts-header">
              <span className="demo-accounts-label">QUICK-FILL DEMO ACCOUNTS</span>
              <span className="muted small mono">RBAC</span>
            </div>
            <div className="demo-buttons">
              {DEMO_ACCOUNTS.map((acct) => {
                const isSelected =
                  username === acct.username && password === acct.password;
                return (
                  <button
                    key={acct.username}
                    type="button"
                    className={`btn btn-chip ${isSelected ? "is-selected" : ""}`}
                    onClick={() => {
                      setUsername(acct.username);
                      setPassword(acct.password);
                    }}
                  >
                    <span className="mono">{acct.username}</span>
                    <span className={`role-badge role-${acct.role}`}>
                      {acct.role}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
