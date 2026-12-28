import { CodeBlock } from "../../components/ui";
import { DO_NOT_SEND, KEY_PLACEHOLDER, snippets, TROUBLESHOOTING } from "../../lib/snippets";

const SECTIONS = [
  ["quick-start", "Quick start"],
  ["integration", "Integration"],
  ["concepts", "Concepts"],
  ["detection", "Detection"],
  ["root-cause", "Root-cause ranking"],
  ["reports", "Investigation reports"],
  ["security", "Security and data"],
  ["troubleshooting", "Troubleshooting"],
] as const;

/**
 * In-product documentation. The repository's Markdown files (README, INTEGRATION_GUIDE,
 * API_DOCUMENTATION, SECURITY ...) are the complete reference; this page covers what a
 * new user needs to get data in and read the results.
 */
export default function DocsPage() {
  const origin = window.location.origin;
  // Shown with a placeholder host: the Integrations page in the console shows the real endpoint for the deployment.
  const examples = snippets({ httpUrl: "https://ingest.your-sentinel-host", grpcEndpoint: "ingest.your-sentinel-host:4317", key: KEY_PLACEHOLDER });
  return (
    <div className="docs-layout">
      <nav className="glass-card docs-nav" aria-label="Documentation sections">
        {SECTIONS.map(([id, label]) => (
          <a key={id} href={`#${id}`}>
            {label}
          </a>
        ))}
      </nav>

      <div className="stack-lg">
        <h1 className="landing-heading" style={{ margin: 0 }}>Documentation</h1>
        <section className="glass-card docs-section stack" id="quick-start">
          <h2>Quick start</h2>
          <ol>
            <li>Create an account. Your first organization is created with it.</li>
            <li>Open Integrations, create a project, and create an ingestion key for an environment.</li>
            <li>Configure your application's OpenTelemetry exporter with the endpoint and key shown there.</li>
            <li>Send some traffic. The Integrations page confirms the first event; the Overview fills in within a minute.</li>
            <li>Leave it running. Baselines need a few minutes of normal traffic before statistical detection starts; until then conservative fixed thresholds apply.</li>
          </ol>
          <p>
            The console's Integrations page shows the exact endpoint for this deployment and can run a connection test that sends real telemetry through the public endpoint and checks that it was stored.
          </p>
        </section>

        <section className="glass-card docs-section stack" id="integration">
          <h2>Integration</h2>
          <p>
            SentinelAI accepts standard OTLP over HTTP (<code>/v1/traces</code>, <code>/v1/metrics</code>, <code>/v1/logs</code>, protobuf or JSON, gzip supported) and OTLP over gRPC. Authenticate every
            request with the <code>x-sentinel-key</code> header (or <code>Authorization: Bearer</code>). A key belongs to one project and one environment.
          </p>
          {examples.map((snippet) => (
            <details key={snippet.id}>
              <summary>
                <strong>{snippet.label}</strong> — {snippet.intro}
              </summary>
              <div className="stack-sm" style={{ marginTop: "0.75rem" }}>
                {snippet.blocks.map((block) => (
                  <CodeBlock key={block.label} label={block.label} code={block.code} />
                ))}
              </div>
            </details>
          ))}
          <p>
            Runnable sample applications that follow exactly these steps are in the repository under <code>examples/</code>.
          </p>
        </section>

        <section className="glass-card docs-section stack" id="concepts">
          <h2>Concepts</h2>
          <ul>
            <li>
              <strong>Organization</strong> — the tenant. Members have one of four roles: owner, admin, developer, viewer.
            </li>
            <li>
              <strong>Project</strong> — one monitored application or system. <strong>Environment</strong> — development, staging, production or your own. Telemetry, anomalies and incidents belong to one
              environment.
            </li>
            <li>
              <strong>Service</strong> — discovered from the <code>service.name</code> resource attribute.
            </li>
            <li>
              <strong>Anomaly</strong> — one signal of one service away from its baseline for consecutive intervals. <strong>Incident</strong> — related anomalies grouped together, with a status (open,
              acknowledged, investigating, resolved) and a timeline.
            </li>
          </ul>
        </section>

        <section className="glass-card docs-section stack" id="detection">
          <h2>Detection</h2>
          <ul>
            <li>Telemetry is aggregated into fixed intervals per service: request rate, error rate, latency percentiles and error-log rate, plus rollups of your metrics.</li>
            <li>A signal is anomalous when it deviates from its rolling median by more than a robust z-score threshold and by a minimum absolute amount, for consecutive intervals.</li>
            <li>Services with too little history use fixed thresholds and are labelled “cold start”.</li>
            <li>A per-service Isolation Forest model, trained on that service's own history, flags unusual combinations of signals once enough data exists.</li>
            <li>A traffic surge with proportionate latency and no errors is labelled as load, not as a failure. A service that stops receiving traffic because its callers are failing is labelled as starved.</li>
            <li>Sensitivity, cooldown and automatic resolution are configurable per project. Alert rules add your own thresholds. An anomaly can be marked as a false positive and muted.</li>
          </ul>
        </section>

        <section className="glass-card docs-section stack" id="root-cause">
          <h2>Root-cause ranking</h2>
          <p>Each candidate service is scored on factors, and the score is the weighted average over the factors for which the incident has data:</p>
          <ul>
            <li>where failing traces bottom out, and which service's own processing time grew;</li>
            <li>position in the dependency graph relative to the other affected services;</li>
            <li>deployments or configuration changes shortly before the incident;</li>
            <li>which service deviated first and by how much; resource pressure; share of error logs;</li>
            <li>confirmed root causes of similar past incidents.</li>
          </ul>
          <p>
            Scores are for ordering. They are not calibrated probabilities. When traces are missing, the leading score is low, or two candidates are close, the incident is marked uncertain and the reasons are
            listed.
          </p>
        </section>

        <section className="glass-card docs-section stack" id="reports">
          <h2>Investigation reports</h2>
          <p>
            Every incident gets a rule-based report built directly from stored evidence, labelled as not LLM-generated. If the operator has configured an LLM provider, a second report is requested once the
            incident has settled. It is accepted only if it matches the report schema, cites evidence that exists, and names only services that are part of the incident; otherwise the rule-based report stays.
          </p>
          <p>Log lines, trace data and runbooks are passed to the model as untrusted data. Suggested mitigations always require a person to review and act.</p>
        </section>

        <section className="glass-card docs-section stack" id="security">
          <h2>Security and data</h2>
          <ul>
            <li>Passwords are hashed with Argon2id. Sessions are server-side, expire, and can be revoked from My account.</li>
            <li>Ingestion keys and session tokens are stored only as hashes. Keys can be rotated with a grace period and revoked.</li>
            <li>Common secret and personal-data patterns are redacted before telemetry is stored. Redaction is best-effort.</li>
          </ul>
          <p>Do not send:</p>
          <ul>
            {DO_NOT_SEND.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>

        <section className="glass-card docs-section stack" id="troubleshooting">
          <h2>Troubleshooting</h2>
          {TROUBLESHOOTING.map((item) => (
            <details key={item.problem}>
              <summary>{item.problem}</summary>
              <p>{item.fix}</p>
            </details>
          ))}
          <p className="muted small">
            API reference for this deployment: <span className="mono">{origin}/api/docs</span> (available when the operator has not disabled it).
          </p>
        </section>
      </div>
    </div>
  );
}
