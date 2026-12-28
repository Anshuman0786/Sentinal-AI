import React, { useState } from "react";
import { AlertTriangle, Eye, EyeOff, KeyRound, Lock, Mail, Terminal } from "lucide-react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { errorMessage } from "../../api/http";
import { PixelAlertIcon, PixelNodeIcon, PixelTerminalIcon } from "../../components/PixelIcons";
import { PixelLoader } from "../../components/PixelLoader";
import { PixelLogo } from "../../components/PixelLogo";
import { useAuth } from "../../context/AuthContext";

const BOOT_SEQUENCE = [
  { code: "01", label: "OTLP", text: "Ingestion gateway: traces, metrics and logs" },
  { code: "02", label: "SCAN", text: "Baselines and anomaly detectors per service" },
  { code: "03", label: "RANK", text: "Root-cause ranking with cited evidence" },
  { code: "04", label: "AUTH", text: "Awaiting operator credentials" },
];

export default function LoginPage() {
  const { user, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/app";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  if (user) return <Navigate to={from} replace />;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await login(email.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(errorMessage(err, "Sign-in failed"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-stage">
      <div className="login-grid">
        <section className="glass-card terminal-showcase" aria-label="About SentinelAI">
          <div className="terminal-chrome">
            <div className="terminal-dots" aria-hidden="true">
              <span className="term-px term-px--purple" />
              <span className="term-px term-px--blue" />
              <span className="term-px term-px--muted" />
            </div>
            <span className="terminal-title mono">sentinel://auth-gateway --tty0</span>
            <span className="terminal-badge">8-BIT // GLASS</span>
          </div>

          <div className="terminal-hero">
            <div className="terminal-hero-tag">
              <PixelTerminalIcon size={14} />
              <span>INCIDENT INVESTIGATION</span>
            </div>
            <h1 className="terminal-hero-heading">Find where a failure started, with the evidence attached.</h1>
            <p className="terminal-hero-copy">Sign in to inspect service health, correlated incidents, ranked root-cause candidates and investigation reports for your organization.</p>
          </div>

          <div className="terminal-screen" role="presentation">
            {BOOT_SEQUENCE.map((line, index) => (
              <div key={line.code} className="terminal-line" style={{ animationDelay: `${index * 110}ms` }}>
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
              <span>Incident correlation</span>
            </div>
            <div className="capability-pill">
              <PixelNodeIcon size={14} />
              <span>Dependency mapping</span>
            </div>
            <div className="capability-pill">
              <Terminal size={14} />
              <span>Cited evidence</span>
            </div>
          </div>
        </section>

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

          {error && (
            <div className="alert alert-error" role="alert">
              <AlertTriangle size={16} className="alert-icon" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="stack">
            <label className="field">
              <span className="field-label">
                <Mail size={13} aria-hidden="true" />
                <span>Email</span>
              </span>
              <div className="input-wrap">
                <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus autoComplete="username" placeholder="you@company.com" />
              </div>
            </label>

            <label className="field">
              <span className="field-label">
                <Lock size={13} aria-hidden="true" />
                <span>Password</span>
              </span>
              <div className="input-wrap input-wrap--password">
                <input type={showPassword ? "text" : "password"} value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" placeholder="Enter password" />
                <button type="button" className="input-eye-btn" onClick={() => setShowPassword((prev) => !prev)} aria-label={showPassword ? "Hide password" : "Show password"} title={showPassword ? "Hide password" : "Show password"}>
                  {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <button type="submit" className="btn btn-primary btn-auth" disabled={loading}>
              {loading ? (
                <PixelLoader compact label="AUTHENTICATING..." />
              ) : (
                <>
                  <KeyRound size={16} aria-hidden="true" />
                  <span>Sign in</span>
                </>
              )}
            </button>
          </form>

          <div className="auth-links" style={{ marginTop: "1rem" }}>
            <Link to="/forgot-password">Forgot password?</Link>
            <Link to="/register">Create an account</Link>
          </div>
        </section>
      </div>
    </div>
  );
}
