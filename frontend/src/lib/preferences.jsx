import { localStorageColorSchemeManager, MantineProvider, useMantineColorScheme } from '@mantine/core';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { preferencesApi } from '../api/preferences';
import { useAuth } from '../auth/AuthProvider';
import { buildTheme } from '../theme';

/*
 * A person's own preferences, saved on their account so they follow them to any device:
 *   appearance: theme (one of THEMES), scheme (light | dark | auto), density, textSize, motion (full | calm | off), glass
 *   nav: hidden menu entries, pinned shortcuts, section order
 * The last values are also kept on this device, so the right theme shows from the first paint (no flash), even on
 * the sign-in page. Changes apply at once and are saved shortly after (several quick changes make one save).
 */
const KEY = 'hj-prefs';
export const DEFAULT_APPEARANCE = {
  theme: 'sage',
  scheme: 'light',
  density: 'comfortable',
  textSize: 'normal',
  motion: 'full',
  glass: true,
};
export const DEFAULT_NAV = { hidden: [], pinned: [], sectionOrder: [] };

const Ctx = createContext({
  appearance: DEFAULT_APPEARANCE,
  nav: DEFAULT_NAV,
  setAppearance: () => undefined,
  setNav: () => undefined,
  resetNav: () => undefined,
});

const RENAMED = { lavender: 'indigo', earth: 'coral' };

function readLocal() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || 'null');
    const appearance = { ...DEFAULT_APPEARANCE, ...(v?.appearance ?? {}) };
    if (RENAMED[appearance.theme]) appearance.theme = RENAMED[appearance.theme];
    return { appearance, nav: { ...DEFAULT_NAV, ...(v?.nav ?? {}) } };
  } catch {
    return { appearance: DEFAULT_APPEARANCE, nav: DEFAULT_NAV };
  }
}

function writeLocal(v) {
  try {
    localStorage.setItem(KEY, JSON.stringify(v));
  } catch {
    /* storage blocked: preferences still apply for this visit */
  }
}

/** Keeps <html> attributes in step with the appearance, for the CSS in themes.css and glass.css. */
let switchTimer;
function applyToDocument(a) {
  const el = document.documentElement;
  if (el.dataset.hjTheme && el.dataset.hjTheme !== a.theme && a.motion !== 'off') {
    el.classList.add('hj-theme-switching');
    clearTimeout(switchTimer);
    switchTimer = setTimeout(() => el.classList.remove('hj-theme-switching'), 450);
  }
  el.dataset.hjTheme = a.theme;
  el.dataset.motion = a.motion;
  el.dataset.density = a.density;
  el.dataset.glass = a.glass ? 'on' : 'off';
}

function SchemeSync({ scheme }) {
  const { setColorScheme } = useMantineColorScheme();
  // Mantine hands out a new setColorScheme each time the scheme changes; keying the effect on it made this re-apply
  // after every change (and fight any other writer). Only a change of the person's own choice applies here.
  const setRef = useRef(setColorScheme);
  setRef.current = setColorScheme;
  useEffect(() => {
    setRef.current(scheme);
  }, [scheme]);
  return null;
}

/*
 * Light/dark follows the person's preference only. Mantine's default manager also copies the choice between open tabs
 * (the browser's storage event); two tabs with different choices then switched each other back and forth endlessly.
 * This one remembers the value on this device but never listens to other tabs.
 */
const colorSchemeManager = (() => {
  const base = localStorageColorSchemeManager({ key: 'hj-color-scheme' });
  return { ...base, subscribe: () => undefined, unsubscribe: () => undefined };
})();

export function PreferencesProvider({ children }) {
  const { user } = useAuth();
  const [state, setState] = useState(readLocal);
  const timers = useRef({});

  // Before React paints the first time, so the right colours show at once.
  applyToDocument(state.appearance);

  useEffect(() => {
    if (!user || user.mustChangePassword) return;
    let alive = true;
    preferencesApi
      .all()
      .then((r) => {
        if (!alive) return;
        const next = { appearance: { ...DEFAULT_APPEARANCE, ...r.appearance }, nav: { ...DEFAULT_NAV, ...r.nav } };
        setState(next);
        writeLocal(next);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [user]);

  const saveSoon = useCallback(
    (key, value) => {
      writeLocal({ ...readLocal(), [key]: value });
      if (!user) return;
      clearTimeout(timers.current[key]);
      timers.current[key] = setTimeout(() => {
        preferencesApi.save(key, value).catch(() => undefined);
      }, 500);
    },
    [user],
  );

  const setAppearance = useCallback(
    (patch) =>
      setState((s) => {
        const appearance = { ...s.appearance, ...patch };
        saveSoon('appearance', appearance);
        return { ...s, appearance };
      }),
    [saveSoon],
  );
  const setNav = useCallback(
    (patch) =>
      setState((s) => {
        const nav = { ...s.nav, ...(typeof patch === 'function' ? patch(s.nav) : patch) };
        saveSoon('nav', nav);
        return { ...s, nav };
      }),
    [saveSoon],
  );
  const resetNav = useCallback(() => setNav(DEFAULT_NAV), [setNav]);

  const { theme, density, textSize } = state.appearance;
  const mantineTheme = useMemo(() => buildTheme({ theme, density, textSize }), [theme, density, textSize]);
  const value = useMemo(
    () => ({ appearance: state.appearance, nav: state.nav, setAppearance, setNav, resetNav }),
    [state, setAppearance, setNav, resetNav],
  );

  return (
    <Ctx.Provider value={value}>
      <MantineProvider theme={mantineTheme} defaultColorScheme={state.appearance.scheme} colorSchemeManager={colorSchemeManager}>
        <SchemeSync scheme={state.appearance.scheme} />
        {children}
      </MantineProvider>
    </Ctx.Provider>
  );
}

export const usePreferences = () => useContext(Ctx);
