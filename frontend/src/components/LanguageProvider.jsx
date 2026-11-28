import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { settings as settingsApi } from '../api';
import { useAuth } from '../auth/AuthProvider';
import { configureTranslator } from '../lib/translate';

/*
 * Which language and numerals this person sees, and the company's own wording.
 *
 * - The company sets the default language and numerals and may let each person choose (Settings > Language & wording).
 * - A person's own choice is kept on this device. Before sign-in the last choice on the device is used.
 * - The Nepali word list is loaded only when someone picks Nepali, so English users never download it.
 */
const KEY = 'hj-lang';
const Ctx = createContext({
  lang: 'en',
  numerals: 'latin',
  canChoose: true,
  policy: null,
  setLang: () => undefined,
  setNumerals: () => undefined,
  reloadPolicy: async () => undefined,
});

let nepaliDict = null;
async function loadNepali() {
  if (!nepaliDict) {
    const mod = await import('../locales/ne.json');
    nepaliDict = new Map(Object.entries(mod.default));
  }
  return nepaliDict;
}

/** The built-in English -> Nepali words (for the wording screen). */
export async function builtInNepali() {
  return loadNepali();
}

function readSaved() {
  try {
    return JSON.parse(localStorage.getItem(KEY) || 'null');
  } catch {
    return null;
  }
}

function save(v) {
  try {
    localStorage.setItem(KEY, JSON.stringify(v));
  } catch {
    /* storage blocked: the choice lasts until the tab closes */
  }
}

export function LanguageProvider({ children }) {
  const { user } = useAuth();
  const [policy, setPolicy] = useState(null);
  const [own, setOwn] = useState(readSaved);

  const reloadPolicy = useCallback(async () => {
    try {
      const r = await settingsApi.company();
      setPolicy(r.language || null);
    } catch {
      setPolicy(null);
    }
  }, []);

  useEffect(() => {
    if (user && !user.mustChangePassword) void reloadPolicy();
    else setPolicy(null);
  }, [user, reloadPolicy]);

  const canChoose = policy ? policy.allowPersonalChoice !== false : true;
  const lang = (canChoose && own?.lang) || policy?.defaultLanguage || own?.lang || 'en';
  const numerals = (canChoose && own?.numerals) || policy?.numerals || own?.numerals || 'latin';
  const wording = policy?.wording?.[lang];

  useEffect(() => {
    let stale = false;
    (async () => {
      const dict = lang === 'ne' ? await loadNepali() : null;
      if (!stale) configureTranslator({ lang, numerals, dict, wording: wording || {} });
    })();
    return () => {
      stale = true;
    };
  }, [lang, numerals, wording]);

  const value = useMemo(
    () => ({
      lang,
      numerals,
      canChoose,
      policy,
      reloadPolicy,
      setLang: (l) => {
        const next = { ...(own || {}), lang: l };
        setOwn(next);
        save(next);
      },
      setNumerals: (n) => {
        const next = { ...(own || {}), numerals: n };
        setOwn(next);
        save(next);
      },
    }),
    [lang, numerals, canChoose, policy, reloadPolicy, own],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useLanguage = () => useContext(Ctx);
