/** Display formatting helpers. All inputs come straight from the API. */

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString(undefined, { hour12: false });
}

export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return "never";
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1) return `${ms.toFixed(2)} ms`;
  if (ms < 1000) return `${ms.toFixed(ms < 10 ? 1 : 0)} ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(2)} s`;
  return `${(ms / 60000).toFixed(1)} min`;
}

export function formatPercent(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined) return "—";
  return `${(ratio * 100).toFixed(ratio > 0 && ratio < 0.001 ? 2 : digits)}%`;
}

export function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "—";
  const abs = Math.abs(value);
  if (abs >= 1_000_000_000) return `${(value / 1_000_000_000).toFixed(1)}B`;
  if (abs >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (abs >= 10_000) return `${(value / 1000).toFixed(1)}k`;
  return Number.isInteger(value) ? value.toLocaleString() : value.toFixed(digits);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatRate(perSecond: number | null | undefined): string {
  if (perSecond === null || perSecond === undefined) return "—";
  return perSecond >= 1 ? `${formatNumber(perSecond, 1)}/s` : `${formatNumber(perSecond * 60, 1)}/min`;
}

/** Human label for an anomaly or alert signal name. */
export function signalLabel(signal: string): string {
  const known: Record<string, string> = {
    error_rate: "Error rate",
    latency_p50: "Latency p50",
    latency_p95: "Latency p95",
    latency_p99: "Latency p99",
    log_error_rate: "Error logs",
    request_rate: "Request rate",
    traffic_drop: "Traffic drop",
    traffic_spike: "Traffic spike",
    multivariate: "Multivariate",
  };
  if (known[signal]) return known[signal];
  if (signal.startsWith("metric:")) return signal.slice(7);
  if (signal.startsWith("log_signature:")) return "New error message";
  if (signal.startsWith("rule:")) return "Alert rule";
  return signal;
}

export function signalValue(signal: string, value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (signal === "error_rate") return formatPercent(value);
  if (signal.startsWith("latency")) return formatDuration(value);
  return formatNumber(value);
}

export const DETECTOR_LABELS: Record<string, string> = {
  robust_zscore: "Rolling baseline (robust z-score)",
  cold_start_threshold: "Cold-start threshold",
  isolation_forest: "Isolation Forest",
  alert_rule: "Alert rule",
  new_error_signature: "New error signature",
  traffic: "Traffic baseline",
};

export const KIND_LABELS: Record<string, string> = {
  failure: "Failure",
  traffic_spike: "Load",
  upstream_starved: "Starved by upstream",
};
