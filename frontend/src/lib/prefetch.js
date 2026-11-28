/*
 * Warm the most-used pages: after the app has loaded and the browser is idle, fetch their code in the background, so
 * opening them later is instant. Only on a good connection (never when the person asked to save data), one at a time.
 * The bundler gives each dynamic import() its own file; calling it again later reuses the downloaded file.
 */
const COMMON = [
  () => import('../pages/MyDashboardPage'),
  () => import('../pages/manager/ApprovalsPage'),
  () => import('../pages/employee/HomePage'),
  () => import('../pages/employee/MyAttendancePage'),
  () => import('../pages/employee/LeavePage'),
  () => import('../pages/employee/PayslipsPage'),
  () => import('../pages/hr/EmployeesPage'),
];

let started = false;

export function warmCommonPages() {
  if (started || typeof window === 'undefined') return;
  started = true;
  const c = navigator.connection;
  if (c && (c.saveData || /(^|-)2g$/.test(c.effectiveType || ''))) return;
  const idle = window.requestIdleCallback || ((fn) => setTimeout(fn, 1500));
  const next = (i) => {
    if (i >= COMMON.length) return;
    idle(() => {
      COMMON[i]()
        .catch(() => undefined)
        .finally(() => next(i + 1));
    });
  };
  setTimeout(() => next(0), 2500);
}
