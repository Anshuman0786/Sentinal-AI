/** Shapes returned by the SentinelAI API (see API_DOCUMENTATION.md). */

export type Role = "owner" | "admin" | "developer" | "viewer";
export type Severity = "critical" | "high" | "medium" | "low";
export type IncidentStatus = "open" | "acknowledged" | "investigating" | "resolved";
export type Health = "healthy" | "degraded" | "failing" | "no_data" | "unknown";

export interface User {
  id: string;
  email: string;
  full_name: string;
  email_verified: boolean;
  preferences: Record<string, unknown>;
  created_at: string;
}

export interface MembershipInfo {
  org_id: string;
  org_name: string;
  org_slug: string;
  role: Role;
}

export interface SessionInfo {
  user: User;
  memberships: MembershipInfo[];
  csrf_token: string;
  expires_at: string;
}

export interface Environment {
  id: string;
  name: string;
  kind: string;
  first_event_at: string | null;
  last_event_at: string | null;
  connected: boolean;
}

export interface Project {
  id: string;
  name: string;
  slug: string;
  description: string;
  settings: Record<string, number | boolean>;
  is_demo: boolean;
  created_at: string;
  environments: Environment[];
}

export interface Paged<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
}

export interface Anomaly {
  id: string;
  service: string;
  signal: string;
  kind: string;
  detector: string;
  model_version: string;
  severity: Severity;
  score: number;
  value: number | null;
  baseline: number | null;
  deviation: number | null;
  started_at: string;
  last_seen_at: string;
  ended_at: string | null;
  status: "open" | "closed";
  incident_id: string | null;
  suppressed: boolean;
  details: Record<string, unknown>;
}

export interface IncidentSummary {
  id: string;
  number: number;
  title: string;
  summary: string;
  severity: Severity;
  status: IncidentStatus;
  affected_services: string[];
  root_cause_service: string | null;
  root_cause_uncertain: boolean;
  project_id: string;
  env_id: string;
  assignee_id: string | null;
  assignee_name: string | null;
  started_at: string;
  last_activity_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  signals_recovered_at: string | null;
  analysis_pending: boolean;
  updated_at: string;
}

export interface Factor {
  value: number;
  weight: number;
  available: boolean;
  note: string;
}

export interface Candidate {
  id: string;
  rank: number;
  service: string;
  category: string;
  score: number;
  is_symptom: boolean;
  factors: Record<string, Factor>;
  explanation: string;
  ranker_version: string;
}

export interface EvidenceItem {
  id: string;
  key: string;
  kind: "log" | "metric" | "trace" | "deployment" | "incident" | "runbook";
  service: string | null;
  ts: string | null;
  summary: string;
  snippet: string;
  ref: Record<string, unknown>;
  relevance: number;
}

export interface TimelineEntry {
  id: string;
  kind: string;
  message: string;
  actor: string | null;
  occurred_at: string;
  created_at: string;
}

export interface Statement {
  text: string;
  evidence: string[];
}

export interface ReportContent {
  incident_summary: string;
  severity: Severity;
  affected_services: string[];
  symptoms: Statement[];
  timeline: Array<{ time: string; event: string; evidence: string[] }>;
  probable_root_cause: { service: string | null; category: string; statement: string; evidence: string[]; uncertain: boolean };
  alternatives: Array<{ service: string; statement: string; why_less_likely: string; evidence: string[] }>;
  uncertainty: string[];
  mitigations: Array<{ action: string; rationale: string; evidence: string[]; requires_approval: boolean }>;
  verification: string[];
  score_note: string;
  evidence_index: Record<string, { kind: string; service: string | null; summary: string; ts: string | null }>;
}

export interface Report {
  id: string;
  incident_id: string;
  version: number;
  generator: string;
  is_llm: boolean;
  content: ReportContent;
  validation: Record<string, unknown>;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  created_at: string;
}

export interface FeedbackEntry {
  id: string;
  target: string;
  verdict: "correct" | "incorrect" | "uncertain";
  candidate_service: string | null;
  actual_service: string | null;
  comment: string | null;
  user: string | null;
  created_at: string;
}

export interface IncidentDetail extends IncidentSummary {
  project_name: string | null;
  environment_name: string | null;
  analysis_error: string | null;
  anomalies: Anomaly[];
  candidates: Candidate[];
  evidence: EvidenceItem[];
  timeline: TimelineEntry[];
  report: Report | null;
  report_versions: Array<{ version: number; generator: string; is_llm: boolean; created_at: string }>;
  feedback: FeedbackEntry[];
}

export interface ServiceRow {
  name: string;
  version: string | null;
  first_seen_at: string;
  last_seen_at: string;
  health: Health;
  open_anomalies: number;
  request_rate: number;
  error_rate: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  p99_ms: number | null;
  requests: number;
}

export interface SeriesPoint {
  t: string;
  [metric: string]: number | string | null;
}

export interface Overview {
  environment: { id: string; name: string; kind: string };
  incidents: { active: number; critical: number; resolved: number };
  services: Record<"healthy" | "degraded" | "failing" | "no_data", number>;
  request_rate: number;
  error_rate: number | null;
  latency: { p50_ms: number | null; p95_ms: number | null; p99_ms: number | null };
  ingestion: { first_event_at: string | null; last_event_at: string | null; connected: boolean; last_processed_bucket: string | null };
  step_seconds: number;
  series: SeriesPoint[];
  incident_trend: Array<{ day: string; total: number; severe: number }>;
  recent_anomalies: Anomaly[];
}
