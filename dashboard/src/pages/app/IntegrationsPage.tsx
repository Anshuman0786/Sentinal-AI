import { useState } from "react";
import { CheckCircle2, CircleDashed, KeyRound, PlayCircle, Plug, XCircle } from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../../api/http";
import { CodeBlock, DataState, EmptyState, ErrorAlert, PageHeader, Tabs } from "../../components/ui";
import { useWorkspace } from "../../context/WorkspaceContext";
import { useAction, useApi } from "../../hooks/useApi";
import { formatDateTime, formatRelative } from "../../lib/format";
import { DO_NOT_SEND, KEY_PLACEHOLDER, snippets, TROUBLESHOOTING } from "../../lib/snippets";
import type { Environment, Project } from "../../types";

interface Onboarding {
  ingest_http_url: string;
  ingest_grpc_endpoint: string;
  auth_header: string;
  environments: Environment[];
  services_seen: number;
  active_keys: number;
}

interface TestResult {
  ok: boolean;
  elapsed_ms: number;
  stages: Array<{ stage: string; ok: boolean; detail: string }>;
}

const STAGE_LABELS: Record<string, string> = { key_issued: "Temporary key issued", gateway_accepted: "Ingestion endpoint accepted the request", stored: "Telemetry stored and queryable" };

function CreateProject() {
  const { orgPath, reloadProjects, setProject, can } = useWorkspace();
  const [name, setName] = useState("");
  const create = useAction(async () => {
    const project = await api.post<Project>(`${orgPath}/projects`, { name: name.trim() });
    reloadProjects();
    setProject(project.id);
  });
  if (!can("developer")) return <EmptyState title="No projects yet">Ask an organization developer or admin to create a project.</EmptyState>;
  return (
    <section className="glass-card stack">
      <h2 className="section-heading">Create your first project</h2>
      <p className="muted">A project is one application or system you want to monitor, for example “E-commerce backend”. It gets development, staging and production environments.</p>
      <form
        className="form-actions"
        onSubmit={(e) => {
          e.preventDefault();
          void create.run();
        }}
      >
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Project name" aria-label="Project name" minLength={2} maxLength={128} required style={{ flex: 1, minWidth: "14rem" }} />
        <button type="submit" className="btn btn-primary" disabled={create.pending || name.trim().length < 2}>
          Create project
        </button>
      </form>
      {create.error && <ErrorAlert message={create.error} />}
    </section>
  );
}

export default function IntegrationsPage() {
  const { orgPath, project, env, setEnv, projectsLoading, can } = useWorkspace();
  const base = orgPath && project ? `${orgPath}/projects/${project.id}` : null;
  // Poll quickly so "first event received" shows up while the user is watching.
  const { data, error, loading, reload } = useApi<Onboarding>(base ? `${base}/onboarding` : null, undefined, 5000);
  const [newKey, setNewKey] = useState<{ key: string; envId: string } | null>(null);
  const [language, setLanguage] = useState("python");
  const [test, setTest] = useState<TestResult | null>(null);

  const createKey = useAction(async () => {
    if (!base || !env) return;
    const created = await api.post<{ key: string }>(`${base}/keys`, { name: `${env.name} key`, env_id: env.id });
    setNewKey({ key: created.key, envId: env.id });
    reload();
  });
  const runTest = useAction(async () => {
    if (!base || !env) return;
    setTest(null);
    setTest(await api.post<TestResult>(`${base}/connection-test`, { env_id: env.id }));
    reload();
  });

  if (projectsLoading) return <DataState loading error={null}>{null}</DataState>;
  if (!project) {
    return (
      <div className="stack-lg">
        <PageHeader kicker="CONNECT AN APPLICATION" title="Integrations" description="Send traces, metrics and logs from your own services with OpenTelemetry." icon={<Plug size={14} />} />
        <CreateProject />
      </div>
    );
  }

  const status = data?.environments.find((e) => e.id === env?.id) ?? null;
  const visibleKey = newKey && newKey.envId === env?.id ? newKey.key : KEY_PLACEHOLDER;
  const target = { httpUrl: data?.ingest_http_url ?? "", grpcEndpoint: data?.ingest_grpc_endpoint ?? "", key: visibleKey };
  const all = snippets(target);
  const current = all.find((s) => s.id === language) ?? all[0];

  return (
    <div className="stack-lg">
      <PageHeader
        kicker={`${project.name} / ${env?.name ?? ""}`.toUpperCase()}
        title="Integrations"
        description="Connect an application using standard OpenTelemetry. No SentinelAI-specific SDK is required."
        icon={<Plug size={14} />}
        actions={
          <div className="filters">
            <select value={env?.id ?? ""} onChange={(e) => setEnv(e.target.value)} aria-label="Environment to connect">
              {project.environments.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.name}
                </option>
              ))}
            </select>
          </div>
        }
      />

      <DataState loading={loading} error={error} onRetry={reload} loadingLabel="LOADING INTEGRATION DETAILS...">
        {data && env && (
          <>
            <section className="glass-card stack" aria-label="Connection status">
              <div className="section-heading-row">
                <h2 className="section-heading">Connection status</h2>
                <span className={`badge ${status?.connected ? "health-healthy" : status?.first_event_at ? "health-degraded" : "health-no_data"}`}>
                  <span className="health-dot" aria-hidden="true" />
                  {status?.connected ? "Receiving telemetry" : status?.first_event_at ? "No recent telemetry" : "Waiting for first event"}
                </span>
              </div>
              <dl className="key-value">
                <dt>Environment</dt>
                <dd>{env.name}</dd>
                <dt>First event</dt>
                <dd>{status?.first_event_at ? formatDateTime(status.first_event_at) : "not received yet"}</dd>
                <dt>Last event</dt>
                <dd>{status?.last_event_at ? `${formatRelative(status.last_event_at)} (${formatDateTime(status.last_event_at)})` : "—"}</dd>
                <dt>Services discovered</dt>
                <dd>{data.services_seen} in this project</dd>
                <dt>Active keys</dt>
                <dd>{data.active_keys} in this project</dd>
              </dl>
              {status?.connected && (
                <div className="form-actions">
                  <Link to="/app" className="btn btn-primary btn-compact">
                    Open overview
                  </Link>
                  <Link to="/app/live" className="btn btn-secondary btn-compact">
                    Watch live telemetry
                  </Link>
                </div>
              )}
            </section>

            <section className="glass-card steps" aria-label="Setup steps">
              <div className={`step stack-sm ${data.active_keys > 0 ? "is-done" : ""}`}>
                <h2 className="section-heading">Create an ingestion key</h2>
                <p className="muted">Keys identify the project and environment. They are write-only: a key can send telemetry but cannot read anything.</p>
                {newKey && newKey.envId === env.id ? (
                  <div className="stack-sm">
                    <div className="notice notice--warn">Copy this key now. It is stored only as a hash and cannot be shown again.</div>
                    <CodeBlock label={`INGESTION KEY · ${env.name.toUpperCase()}`} code={newKey.key} />
                  </div>
                ) : can("developer") ? (
                  <div className="form-actions">
                    <button type="button" className="btn btn-primary btn-compact" onClick={() => createKey.run()} disabled={createKey.pending}>
                      <KeyRound size={14} aria-hidden="true" />
                      <span>Create key for {env.name}</span>
                    </button>
                    <Link to="/app/keys" className="small">
                      Manage, rotate or revoke keys
                    </Link>
                  </div>
                ) : (
                  <p className="muted small">Your role cannot create keys. Ask a developer or admin for one.</p>
                )}
                {createKey.error && <ErrorAlert message={createKey.error} />}
              </div>

              <div className="step stack-sm">
                <h2 className="section-heading">Instrument your application</h2>
                <dl className="key-value">
                  <dt>OTLP/HTTP endpoint</dt>
                  <dd>{data.ingest_http_url}</dd>
                  <dt>OTLP/gRPC endpoint</dt>
                  <dd>{data.ingest_grpc_endpoint}</dd>
                  <dt>Authentication</dt>
                  <dd>{data.auth_header} &nbsp;(or Authorization: Bearer {KEY_PLACEHOLDER})</dd>
                </dl>
                <Tabs label="Language or tool" value={language} onChange={setLanguage} tabs={all.map((s) => ({ id: s.id, label: s.label }))} />
                <p className="muted">{current.intro}</p>
                {current.blocks.map((block) => (
                  <CodeBlock key={block.label} label={block.label} code={block.code} />
                ))}
                {visibleKey === KEY_PLACEHOLDER && <p className="muted small">Replace {KEY_PLACEHOLDER} with your key. Create a key above to have it filled in for this session.</p>}
              </div>

              <div className={`step stack-sm ${status?.first_event_at ? "is-done" : ""}`}>
                <h2 className="section-heading">Confirm telemetry arrives</h2>
                <p className="muted">
                  Start your application and make a few requests. This page updates every few seconds; the status above changes to “Receiving telemetry” when the first event is stored.
                </p>
                {can("developer") && (
                  <div className="stack-sm">
                    <div className="form-actions">
                      <button type="button" className="btn btn-secondary btn-compact" onClick={() => runTest.run()} disabled={runTest.pending}>
                        <PlayCircle size={14} aria-hidden="true" />
                        <span>{runTest.pending ? "Testing the ingestion path…" : "Run connection test"}</span>
                      </button>
                      <span className="muted small">Sends one real test log through the public endpoint with a temporary key and checks it was stored.</span>
                    </div>
                    {runTest.error && <ErrorAlert message={runTest.error} />}
                    {test && (
                      <div className={`notice ${test.ok ? "" : "notice--warn"}`} role="status">
                        <strong>{test.ok ? `Ingestion path works (${test.elapsed_ms} ms).` : "The ingestion path is not working end to end."}</strong>
                        <ul className="stage-list" style={{ marginTop: "0.5rem" }}>
                          {test.stages.map((s) => (
                            <li key={s.stage}>
                              {s.ok ? <CheckCircle2 size={14} className="ok-text" aria-hidden="true" /> : <XCircle size={14} className="fail-text" aria-hidden="true" />}
                              <span>
                                <strong>{STAGE_LABELS[s.stage] ?? s.stage}</strong> — {s.ok ? "ok" : "failed"}: {s.detail}
                              </span>
                            </li>
                          ))}
                          {test.stages.length < 3 && (
                            <li>
                              <CircleDashed size={14} className="muted" aria-hidden="true" />
                              <span className="muted">Later stages were skipped.</span>
                            </li>
                          )}
                        </ul>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </section>

            <div className="grid-2">
              <section className="glass-card stack-sm">
                <h2 className="section-heading">Troubleshooting</h2>
                {TROUBLESHOOTING.map((item) => (
                  <details key={item.problem}>
                    <summary>{item.problem}</summary>
                    <p className="muted small" style={{ marginTop: "0.35rem" }}>
                      {item.fix}
                    </p>
                  </details>
                ))}
              </section>
              <section className="glass-card stack-sm">
                <h2 className="section-heading">What not to send</h2>
                <p className="muted small">
                  SentinelAI redacts common secret and personal-data patterns before storing telemetry, but redaction is best-effort. Do not put these in span attributes, log messages or metric labels:
                </p>
                <ul className="report-list small">
                  {DO_NOT_SEND.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
                <p className="muted small">Avoid high-cardinality metric labels such as user or request ids; series beyond the plan limit are dropped.</p>
              </section>
            </div>
          </>
        )}
      </DataState>
    </div>
  );
}
