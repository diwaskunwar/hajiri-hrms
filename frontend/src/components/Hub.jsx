import { Tabs } from '@mantine/core';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthProvider';
import { useFeatures } from '../lib/features';
import { allPaths } from '../lib/navigation';
import { EmbeddedContext } from './embedded';
import { PageHeader } from './PageHeader';

/** `feature` hides the tab while that module is switched off under Settings → Features. */
/** One page with a title and tabs; each tab has its own URL so links and the back button work. When the sidebar
 * already lists every tab (as sub-pages), the tabs are not repeated here: the header names the open one instead. */
const IN_SIDEBAR = new Set(allPaths());

export function Hub({ title, subtitle, tabs }) {
  const { hasRole } = useAuth();
  const { on } = useFeatures();
  const loc = useLocation();
  const nav = useNavigate();
  const visible = tabs.filter((t) => t.show !== false && on(t.feature) && (!t.roles || hasRole(...t.roles)));
  const path = loc.pathname.replace(/\/$/, '');
  const active = visible.find((t) => t.path === path);
  if (!active) return visible[0] ? <Navigate to={visible[0].path} replace /> : <Navigate to="/" replace />;
  const inSidebar = visible.every((t) => IN_SIDEBAR.has(t.path));
  const sub = subtitle ?? (inSidebar && visible.length > 1 ? active.label : null);
  return (
    <>
      <PageHeader title={title} {...(sub ? { subtitle: sub } : {})}>
        {visible.length > 1 && !inSidebar ? (
          <Tabs value={active.path} onChange={(v) => v && nav(v)} keepMounted={false} variant="unstyled">
            <Tabs.List>
              {visible.map((t) => (
                <Tabs.Tab key={t.path} value={t.path}>
                  {t.label}
                </Tabs.Tab>
              ))}
            </Tabs.List>
          </Tabs>
        ) : null}
      </PageHeader>
      <EmbeddedContext.Provider value>
        <div className="hj-embedded">{active.element}</div>
      </EmbeddedContext.Provider>
    </>
  );
}
