import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { activeLink, allPaths, NAV_SECTIONS } from './navigation';

// Every route the app declares (App.jsx) and every hub tab (pages/hubs.jsx), as plain path strings.
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const declared = new Set(
  [...`${src('../App.jsx')}\n${src('../pages/hubs.jsx')}`.matchAll(/path(?:=|: )['"]([^'"]+)['"]/g)].map((m) => m[1]),
);

function routed(path) {
  if (declared.has(path)) return true;
  // A hub mounted at /x/* serves /x/anything.
  return [...declared].some((d) => d.endsWith('/*') && path.startsWith(d.slice(0, -1)));
}

describe('sidebar', () => {
  it('links only to pages the app has', () => {
    const missing = allPaths().filter((p) => !routed(p));
    expect(missing).toEqual([]);
  });

  it('lists every hub tab somewhere (nothing reachable only by searching)', () => {
    const tabs = [...src('../pages/hubs.jsx').matchAll(/\{ path: '([^']+)'/g)].map((m) => m[1]);
    const inNav = new Set(allPaths());
    const hidden = tabs.filter(
      (t) => !inNav.has(t) && !['/me/profile', '/me/profile/security', '/me/profile/conduct', '/me/profile/privacy'].includes(t),
    );
    expect(hidden).toEqual([]);
  });

  it('highlights the most specific link', () => {
    const items = NAV_SECTIONS.flatMap((s) => s.items);
    expect(activeLink('/employees/documents', items).item.label).toBe('Documents & signing');
    expect(activeLink('/employees/signatures', items).to).toBe('/employees/signatures');
    expect(activeLink('/employees/0193-abc', items).item.label).toBe('Employees');
    expect(activeLink('/hr/employees/0193-abc', items).item.label).toBe('Employees');
    expect(activeLink('/payroll/runs/12', items).to).toBe('/payroll');
    expect(activeLink('/me/profile/sign', items).item.label).toBe('My documents');
    expect(activeLink('/', items).item.label).toBe('Home');
  });
});
