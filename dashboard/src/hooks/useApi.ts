import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api/http";

type Params = Record<string, string | number | boolean | null | undefined>;

export interface ApiState<T> {
  data: T | null;
  error: string | null;
  /** True only until the first response; refreshes keep showing the previous data. */
  loading: boolean;
  refreshing: boolean;
  reload: () => void;
}

/**
 * Fetch a GET endpoint and keep it fresh.
 * Pass `null` as the path to skip (for example while no environment is selected).
 */
export function useApi<T>(path: string | null, params?: Params, refreshMs = 0): ApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(path !== null);
  const [refreshing, setRefreshing] = useState(false);
  const [tick, setTick] = useState(0);
  const key = path === null ? null : `${path}?${JSON.stringify(params ?? {})}`;
  const lastKey = useRef<string | null>(null);

  useEffect(() => {
    if (key === null || path === null) {
      setData(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    const isNewQuery = lastKey.current !== key;
    lastKey.current = key;
    if (isNewQuery) {
      setLoading(true);
      setData(null);
    } else {
      setRefreshing(true);
    }
    api
      .get<T>(path, params, controller.signal)
      .then((result) => {
        setData(result);
        setError(null);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(errorMessage(err, "Failed to load data"));
      })
      .finally(() => {
        if (controller.signal.aborted) return;
        setLoading(false);
        setRefreshing(false);
      });
    return () => controller.abort();
    // `key` captures path and params by value.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tick]);

  useEffect(() => {
    if (!refreshMs || key === null) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") setTick((t) => t + 1);
    }, refreshMs);
    return () => window.clearInterval(timer);
  }, [refreshMs, key]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, refreshing, reload };
}

/** Run a mutation with pending and error state. */
export function useAction<A extends unknown[], R>(fn: (...args: A) => Promise<R>) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(
    async (...args: A): Promise<R | undefined> => {
      setPending(true);
      setError(null);
      try {
        return await fn(...args);
      } catch (err) {
        setError(errorMessage(err));
        return undefined;
      } finally {
        setPending(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fn]
  );
  return { run, pending, error, clearError: () => setError(null) };
}
