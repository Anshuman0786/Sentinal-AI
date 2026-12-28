import { Activity, ArrowRight, Bell, FileSearch, GitBranch, Network, Plug, ShieldCheck, Workflow } from "lucide-react";
import { Link } from "react-router-dom";
import { PixelAlertIcon, PixelChartIcon, PixelNodeIcon, PixelTerminalIcon } from "../../components/PixelIcons";
import { useAuth } from "../../context/AuthContext";

const CAPABILITIES = [
  { icon: <Plug size={20} />, title: "Standard OpenTelemetry ingestion", text: "Send traces, metrics and logs over OTLP/HTTP or gRPC with a project key. No proprietary agent or SDK." },
  { icon: <Activity size={20} />, title: "Anomaly detection per service", text: "Rolling robust baselines, configurable thresholds and per-service Isolation Forest models, with an explicit cold-start mode for new services." },
  { icon: <Network size={20} />, title: "Dependency map from traces", text: "Service relationships are discovered from distributed traces. Dependencies that are only inferred are marked as such." },
  { icon: <Workflow size={20} />, title: "Incident correlation", text: "Alerts that share time, dependencies, failing traces or error signatures become one incident with a persistent timeline." },
  { icon: <GitBranch size={20} />, title: "Explainable root-cause ranking", text: "Candidates are ranked by failure origin in traces, dependency position, deployments, resource signals and logs. Every factor is shown." },
  { icon: <FileSearch size={20} />, title: "Investigation reports with citations", text: "Each claim in a report links to stored evidence. A rule-based report is always produced; an LLM is optional and its output is validated." },
  { icon: <Bell size={20} />, title: "Notifications", text: "In-app, email, signed webhooks and Slack, routed by project, environment and severity, without repeats for an unchanged incident." },
  { icon: <ShieldCheck size={20} />, title: "Multi-tenant by design", text: "Organizations, projects and environments with role-based access. Isolation is enforced in the API and data layer and covered by tests." },
];

const STEPS = [
  { tag: "01", title: "Connect", text: "Create a project, generate an ingestion key and point your OpenTelemetry exporter at SentinelAI." },
  { tag: "02", title: "Learn", text: "SentinelAI builds per-service baselines for request rate, errors, latency and resource metrics." },
  { tag: "03", title: "Detect", text: "Deviations that persist become anomalies. Related anomalies are grouped into a single incident." },
  { tag: "04", title: "Explain", text: "Candidate causes are ranked, evidence is collected and a structured report is written." },
  { tag: "05", title: "Resolve", text: "Engineers acknowledge, assign and resolve. Their feedback is recorded for evaluation." },
];

const PIPELINE = ["Your services", "OTLP gateway", "Kafka", "Storage", "Detection", "Correlation", "Root-cause ranking", "Report"];

export default function LandingPage() {
  const { user } = useAuth();
  return (
    <div className="landing">
      <section className="landing-hero">
        <div>
          <div className="terminal-hero-tag">
            <PixelTerminalIcon size={14} />
            <span>AIOPS · INCIDENT INVESTIGATION</span>
          </div>
          <h1 className="landing-heading">Know what broke, where it started, and what the evidence is.</h1>
          <p className="landing-lede">
            SentinelAI ingests OpenTelemetry data from your services, detects abnormal behaviour, groups related alerts into incidents and ranks probable root causes with the logs, traces and metrics that
            support them.
          </p>
          <div className="landing-cta">
            <Link to={user ? "/app" : "/register"} className="btn btn-primary">
              <span>{user ? "Open console" : "Create an account"}</span>
              <ArrowRight size={15} aria-hidden="true" />
            </Link>
            <Link to="/docs" className="btn btn-secondary">
              Read the documentation
            </Link>
          </div>
        </div>

        <div className="glass-card terminal-showcase" aria-label="Example of the investigation flow">
          <div className="terminal-chrome">
            <div className="terminal-dots" aria-hidden="true">
              <span className="term-px term-px--purple" />
              <span className="term-px term-px--blue" />
              <span className="term-px term-px--muted" />
            </div>
            <span className="terminal-title mono">illustration — not live data</span>
          </div>
          <div className="terminal-screen" role="presentation">
            {[
              ["DETECT", "error rate on three services left its baseline"],
              ["GROUP", "three anomalies share failing traces: one incident"],
              ["TRACE", "failing requests bottom out in one downstream service"],
              ["RANK", "that service leads; its callers are marked as symptoms"],
              ["CITE", "report lists the log lines and spans behind each claim"],
            ].map(([tag, text], index) => (
              <div key={tag} className="terminal-line" style={{ animationDelay: `${index * 110}ms` }}>
                <span className="terminal-line-tag">{tag}</span>
                <span className="terminal-line-text mono">{text}</span>
              </div>
            ))}
          </div>
          <div className="terminal-capabilities">
            <div className="capability-pill">
              <PixelAlertIcon size={14} />
              <span>Incidents</span>
            </div>
            <div className="capability-pill">
              <PixelNodeIcon size={14} />
              <span>Dependencies</span>
            </div>
            <div className="capability-pill">
              <PixelChartIcon size={14} />
              <span>Evidence</span>
            </div>
          </div>
        </div>
      </section>

      <section id="capabilities" className="stack-lg">
        <div>
          <h2 className="landing-section-title">Capabilities</h2>
          <p className="muted">What the current release does.</p>
        </div>
        <div className="kpi-grid">
          {CAPABILITIES.map((c) => (
            <article key={c.title} className="glass-card feature-card">
              <span className="feature-icon">{c.icon}</span>
              <h3>{c.title}</h3>
              <p>{c.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section id="how-it-works" className="stack-lg">
        <div>
          <h2 className="landing-section-title">How it works</h2>
          <p className="muted">From first telemetry to a resolved incident.</p>
        </div>
        <div className="glass-card pipeline" aria-label="Processing pipeline">
          {PIPELINE.map((step, index) => (
            <span key={step} style={{ display: "contents" }}>
              <span className="pipeline-step">{step}</span>
              {index < PIPELINE.length - 1 && <ArrowRight size={14} className="pipeline-arrow" aria-hidden="true" />}
            </span>
          ))}
        </div>
        <div className="grid-3">
          {STEPS.map((s) => (
            <article key={s.tag} className="glass-card feature-card">
              <span className="rank-pill rank-pill--primary">{s.tag}</span>
              <h3>{s.title}</h3>
              <p>{s.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="glass-card stack">
        <h2 className="landing-section-title">What to expect</h2>
        <ul className="report-list">
          <li>Ranking scores order candidates by evidence. They are not probabilities, and the product says so when the evidence is weak.</li>
          <li>Detection works on closed time intervals, so an incident opens tens of seconds to a few minutes after a failure starts, depending on configuration.</li>
          <li>Suggested mitigations are suggestions. SentinelAI never changes your systems.</li>
          <li>This is a release candidate. Its security and reliability have not been independently audited; see the documentation for measured results and known limitations.</li>
        </ul>
        <div className="landing-cta">
          <Link to="/pricing" className="btn btn-secondary">
            View plans
          </Link>
          <Link to="/docs#integration" className="btn btn-secondary">
            Integration guide
          </Link>
        </div>
      </section>
    </div>
  );
}
