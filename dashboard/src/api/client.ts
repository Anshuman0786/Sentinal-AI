import type {
  FeedbackItem,
  FeedbackVerdict,
  IncidentDetail,
  IncidentSummary,
  TokenResponse,
} from "../types";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

const TOKEN_STORAGE_KEY = "sentinel_token";

function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function apiFetch<T>(
  path: string,
  body?: object
): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...(body && { method: "POST", body: JSON.stringify(body) }),
    headers,
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const errBody = await response.json();
      if (errBody?.detail) {
        message = String(errBody.detail);
      }
    } catch {
      // keep default error message
    }
    throw new Error(message);
  }

  return response.json() as Promise<T>;
}

export async function loginRequest(
  username: string,
  password: string
): Promise<TokenResponse> {
  return apiFetch("/auth/login", { username, password });
}

export async function getIncidents(): Promise<IncidentSummary[]> {
  return apiFetch<IncidentSummary[]>("/incidents");
}

export async function getIncidentDetail(id: string): Promise<IncidentDetail> {
  return apiFetch<IncidentDetail>(`/incidents/${encodeURIComponent(id)}`);
}

export async function submitFeedback(payload: {
  incident_id: string;
  root_cause_id?: string | null;
  verdict: FeedbackVerdict;
  comment?: string;
}): Promise<FeedbackItem> {
  return apiFetch("/feedback", payload);
}
