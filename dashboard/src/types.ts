export type UserRole = "admin" | "engineer" | "viewer";

export interface UserInfo {
  id: string;
  username: string;
  role: UserRole;
  full_name: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: UserInfo;
}

export type Severity = "critical" | "high" | "medium" | "low";
export type IncidentStatus = "open" | "investigating" | "resolved";

export interface IncidentSummary {
  id: string;
  title: string;
  summary: string;
  severity: Severity;
  status: IncidentStatus;
  affected_services: string[];
  started_at: string;
  resolved_at: string | null;
  created_at: string;
}

export interface EvidenceItem {
  id: string;
  type: "log" | "metric" | "trace" | "deployment";
  source_service: string;
  timestamp: string;
  summary: string;
  snippet: string;
  metadata: Record<string, unknown>;
}

export interface RootCause {
  id: string;
  incident_id: string;
  rank: number;
  title: string;
  service: string;
  confidence: number;
  category: "database" | "deployment" | "network" | "resource" | "unknown";
  description: string;
  evidence: EvidenceItem[];
}

export interface TimelineEvent {
  timestamp: string;
  event: string;
  service?: string | null;
}

export interface Report {
  id: string;
  incident_id: string;
  summary: string;
  impact: string;
  timeline: TimelineEvent[];
  recommended_actions: string[];
  generated_by: string;
  created_at: string;
}

export type FeedbackVerdict = "correct" | "incorrect" | "uncertain";

export interface FeedbackItem {
  id: string;
  incident_id: string;
  root_cause_id: string | null;
  user_id: string;
  username: string | null;
  verdict: FeedbackVerdict;
  comment: string | null;
  created_at: string;
}

export interface IncidentDetail extends IncidentSummary {
  root_causes: RootCause[];
  report: Report | null;
  feedback: FeedbackItem[];
}
