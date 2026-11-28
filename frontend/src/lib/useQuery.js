import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage } from '../api/client';
import { CACHE, remember } from './queryCache';

/*
 * Stale-while-revalidate cache for useQuery. Opening a page you saw a moment ago shows its last data at once and
 * refreshes it in the background, instead of a blank loading state on every visit. Entries are keyed by the fetcher's
 * source text and its deps (the same request gives the same key), kept for the browser tab only, capped in number,
 * and dropped on sign-out, company switch or an ended session (clearQueryCache, called by the API client).
 */
const FRESH_MS = 15_000; // within this, a remount does not refetch at all

export { clearQueryCache } from './queryCache';

function keyOf(fetcher, deps) {
  try {
    return `${fetcher.toString()}|${JSON.stringify(deps)}`;
  } catch {
    return null;
  }
}

/** Data hook: runs the fetcher when deps change; ignores stale responses; shows cached data while it refreshes. */
export function useQuery(fetcher, deps, opts = {}) {
  const enabled = opts.enabled ?? true;
  const key = opts.cache === false ? null : keyOf(fetcher, deps);
  const hit = key ? CACHE.get(key) : undefined;
  const [data, setDataState] = useState(hit ? hit.data : null);
  const [loading, setLoading] = useState(!hit && enabled);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const seq = useRef(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const keyRef = useRef(key);
  keyRef.current = key;

  const run = useCallback(
    async (force = true) => {
      if (!enabled) {
        setLoading(false);
        return;
      }
      const k = keyRef.current;
      const cached = k ? CACHE.get(k) : undefined;
      if (cached) {
        setDataState(cached.data);
        setLoading(false);
        if (!force && Date.now() - cached.at < FRESH_MS) return;
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      const id = ++seq.current;
      setError(null);
      try {
        const d = await fetcherRef.current();
        remember(k, d);
        if (id === seq.current) setDataState(d);
      } catch (e) {
        if (id === seq.current) setError(errorMessage(e));
      } finally {
        if (id === seq.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [enabled],
  );

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    void run(false);
  }, [run, ...deps]);

  const setData = useCallback((d) => {
    setDataState((prev) => {
      const next = typeof d === 'function' ? d(prev) : d;
      remember(keyRef.current, next);
      return next;
    });
  }, []);

  const reload = useCallback(() => run(true), [run]);
  return { data, loading, refreshing, error, reload, setData };
}

/** Wrap an async action with busy state and a toast on failure. */
export function useAction(fn) {
  const [busy, setBusy] = useState(false);
  const wrapped = useCallback(
    async (...args) => {
      setBusy(true);
      try {
        await fn(...args);
      } finally {
        setBusy(false);
      }
    },
    [fn],
  );
  return [wrapped, busy];
}
