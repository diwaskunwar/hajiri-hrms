/**
 * The page-data cache behind useQuery (stale-while-revalidate). The API client marks everything stale after any change
 * (POST, PUT, PATCH, DELETE) and clears it when the session ends or the company changes.
 */
export const CACHE = new Map();
const MAX_ENTRIES = 300;

export function clearQueryCache() {
  CACHE.clear();
}

/** After a change was saved: keep showing cached pages, but refetch every one on its next visit. */
export function markQueriesStale() {
  for (const v of CACHE.values()) v.at = 0;
}

export function remember(key, data) {
  if (!key) return;
  CACHE.delete(key);
  CACHE.set(key, { data, at: Date.now() });
  if (CACHE.size > MAX_ENTRIES) CACHE.delete(CACHE.keys().next().value);
}
