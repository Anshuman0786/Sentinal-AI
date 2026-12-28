/** Shared types and building blocks for the observability pages (services, map, live, metrics, logs, traces, anomalies). */
import { useCallback, useRef, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../api/http";
import { useWorkspace } from "../context/WorkspaceContext";
import { useApi } from "../hooks/useApi";
import type { ServiceRow } from "../types";

/** Prefix the API puts on dependencies that are only seen from client spans (not instrumented). */
export const EXTERNAL_PREFIX = "ext:";

export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}

export interface LogRow {
  id: string;
  ts: string;
  service: string;
  severity: string;
  severity_number: number;
  body: string;
  trace_id: string | null;
  span_id: string | null;
  attributes: Record<string, unknown> | null;
}

export interface TraceRow {
  trace_id: string;
  root_service: string;
  root_name: string;
  start_time: string;
  duration_ms: number;
  http_status: number | null;
  has_error: boolean;
  span_count: number;
  service_count: number;
}

const SEVERITY_CLASS: Record<string, string> = {
  FATAL: "sev-critical",
  ERROR: "sev-critical",
  WARN: "sev-medium",
  INFO: "sev-low",
};

/** Log severity as a badge. The severity name is always printed, so colour is never the only cue. */
export function LogSeverityBadge({ severity }: { severity: string }) {
  return <span className={`badge ${SEVERITY_CLASS[severity.toUpperCase()] ?? "badge-neutral"}`}>{severity}</span>;
}

/** Service name as a link to its detail page; uninstrumented dependencies have no page and render as text. */
export function ServiceLink({ name, chip = false }: { name: string; chip?: boolean }) {
  if (name.startsWith(EXTERNAL_PREFIX)) {
    return (
      <span className={chip ? "service-chip" : undefined} title="Not instrumented: seen only from its callers">
        {name.slice(EXTERNAL_PREFIX.length)} <span className="muted small">(external)</span>
      </span>
    );
  }
  return (
    <Link to={`/app/services/${encodeURIComponent(name)}`} className={chip ? "service-chip" : undefined}>
      {name}
    </Link>
  );
}

/** Dropdown of the services known in the selected environment. Keeps an unknown current value selectable. */
export function ServiceSelect({ value, onChange }: { value: string; onChange: (service: string) => void }) {
  const { envPath, minutes } = useWorkspace();
  const { data } = useApi<{ items: ServiceRow[] }>(envPath ? `${envPath}/services` : null, { minutes });
  const names = (data?.items ?? []).map((s) => s.name);
  if (value && !names.includes(value)) names.unshift(value);
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Service">
      <option value="">All services</option>
      {names.map((name) => (
        <option key={name} value={name}>
          {name}
        </option>
      ))}
    </select>
  );
}

/** Button for the first cell of an expandable table row. */
export function ExpandButton({ open, onToggle, label }: { open: boolean; onToggle: () => void; label: string }) {
  return (
    <button type="button" className="icon-btn row-expand" onClick={onToggle} aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} ${label}`}>
      {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
    </button>
  );
}

export function JsonBlock({ value, emptyLabel }: { value: unknown; emptyLabel: string }) {
  const isEmpty = value === null || value === undefined || (typeof value === "object" && Object.keys(value as object).length === 0);
  if (isEmpty) return <p className="muted small">{emptyLabel}</p>;
  return <pre className="evidence-snippet json-block">{JSON.stringify(value, null, 2)}</pre>;
}

/** Read and write filters in the URL query string so filtered views can be linked and survive reloads. */
export function useUrlFilters() {
  const [search, setSearch] = useSearchParams();
  const get = (key: string) => search.get(key) ?? "";
  const set = useCallback(
    (changes: Record<string, string>) => {
      setSearch(
        (previous) => {
          const next = new URLSearchParams(previous);
          for (const [key, value] of Object.entries(changes)) {
            if (value) next.set(key, value);
            else next.delete(key);
          }
          return next;
        },
        { replace: true }
      );
    },
    [setSearch]
  );
  return { get, set };
}

type Params = Record<string, string | number | boolean | null | undefined>;

/**
 * Cursor-paginated list. The first page follows the auto-refresh interval; once
 * older pages are loaded auto-refresh stops so rows do not shift under the reader.
 */
export function useCursorList<T>(path: string | null, params: Params, refreshMs: number) {
  const key = `${path}?${JSON.stringify(params)}`;
  const keyRef = useRef(key);
  keyRef.current = key;
  const [extra, setExtra] = useState<{ key: string; items: T[]; cursor: string | null } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const older = extra && extra.key === key ? extra : null;
  const first = useApi<CursorPage<T>>(path, params, older ? 0 : refreshMs);
  const cursor = older ? older.cursor : first.data?.next_cursor ?? null;

  const loadMore = async () => {
    if (!path || !cursor || loadingMore) return;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await api.get<CursorPage<T>>(path, { ...params, cursor });
      if (keyRef.current !== key) return;
      setExtra({ key, items: [...(older?.items ?? []), ...page.items], cursor: page.next_cursor });
    } catch (err) {
      if (keyRef.current === key) setMoreError(errorMessage(err, "Failed to load more"));
    } finally {
      setLoadingMore(false);
    }
  };

  const reload = () => {
    setExtra(null);
    setMoreError(null);
    first.reload();
  };

  return {
    items: first.data ? [...first.data.items, ...(older?.items ?? [])] : null,
    loading: first.loading,
    refreshing: first.refreshing,
    error: first.error,
    reload,
    hasMore: cursor !== null,
    loadMore,
    loadingMore,
    moreError,
    paused: older !== null,
  };
}
