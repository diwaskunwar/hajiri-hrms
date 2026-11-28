import { createTheme, rem, ScrollArea } from '@mantine/core';

import { PALETTES as C, THEMES } from './themes.data.js';

/**
 * Hajiri visual system. Several complete themes (themes.data.js) that anyone can pick in My preferences, each in
 * light and dark: "Sage & Sand" (default: calm green and warm sand, so people feel safe with their pay, leave and
 * personal details), Calm Ocean, Lavender Mist, Warm Earth, Rhododendron, Classic Hajiri and High contrast.
 *
 * - A theme sets the brand colour (actions, "where you are"), the neutrals (gray) and the dark-mode surfaces.
 * - Status colours are shared and softened but clear: clay for problems (never an alarm red), apricot/honey for
 *   "look at this", leaf for done, quiet blue for information. Every text shade used on white meets WCAG AA.
 * - Every color="red|orange|blue|..." in the pages picks these up through the palette names below.
 * - Matching CSS tokens (canvas, lines, glass, background glow) are in styles/themes.css, switched by html[data-hj-theme].
 */
export { THEMES };

export function buildTheme({ theme: key = 'sage', density = 'comfortable', textSize = 'normal' } = {}) {
  const t = THEMES[key] ?? THEMES.sage;
  const scale = textSize === 'large' ? 1.08 : textSize === 'larger' ? 1.16 : 1;
  const compact = density === 'compact';
  return createTheme({
  primaryColor: 'brand',
  // Dark mode uses shade 6 so white text on filled buttons stays readable (4.5:1 or better).
  primaryShade: t.primaryShade ?? { light: 7, dark: 6 },
  autoContrast: true,
  luminanceThreshold: 0.36,
  colors: {
    brand: C[t.brand],
    gray: C[t.gray],
    dark: C[t.dark],
    red: C.clay,
    orange: C.apricot,
    yellow: C.honey,
    green: C.leaf,
    lime: C.leaf,
    teal: C.lagoon,
    cyan: C.lagoon,
    blue: C.dusk,
    indigo: C.dusk,
    violet: C.lavender,
    grape: C.lavender,
    pink: C.rose,
  },
  black: C[t.gray][9],
  // Devanagari falls back to the system's own Nepali font (no extra download): macOS, Windows, Android/Linux.
  fontFamily:
    '"Manrope Variable", Manrope, system-ui, -apple-system, "Segoe UI", "Kohinoor Devanagari", "Nirmala UI", "Noto Sans Devanagari", Mangal, sans-serif',
  fontFamilyMonospace: '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
  headings: {
    fontFamily: '"Manrope Variable", Manrope, system-ui, "Kohinoor Devanagari", "Nirmala UI", "Noto Sans Devanagari", sans-serif',
    fontWeight: '700',
    sizes: {
      h1: { fontSize: rem(28), lineHeight: '1.15' },
      h2: { fontSize: rem(22), lineHeight: '1.2' },
      h3: { fontSize: rem(17), lineHeight: '1.3' },
      h4: { fontSize: rem(15), lineHeight: '1.35' },
    },
  },
  // Sized for reading: 14 px for most text, 15 px body, never below 12.5 px.
  fontSizes: { xs: rem(12.5 * scale), sm: rem(14 * scale), md: rem(15 * scale), lg: rem(16.5 * scale), xl: rem(20 * scale) },
  lineHeights: { xs: '1.5', sm: '1.5', md: '1.6' },
  radius: { xs: rem(4), sm: rem(8), md: rem(10), lg: rem(16), xl: rem(20) },
  defaultRadius: 'md',
  cursorType: 'pointer',
  focusRing: 'auto',
  shadows: {
    xs: '0 1px 2px #2a26201a',
    sm: '0 1px 3px #2a26201a',
    md: '0 6px 18px -4px #2a262024',
    lg: '0 14px 40px -8px #2a26202e',
    xl: '0 24px 70px -12px #2a262038',
  },
  components: {
    Button: { defaultProps: { radius: 'md', fw: 600 } },
    Paper: { defaultProps: { radius: 'lg' } },
    Card: { defaultProps: { radius: 'lg' } },
    Badge: { defaultProps: { radius: 'sm', tt: 'none', fw: 600 } },
    Table: { defaultProps: { fz: 'sm', highlightOnHover: true, verticalSpacing: compact ? 6 : 10, horizontalSpacing: compact ? 'sm' : 'md' } },
    TextInput: { defaultProps: { radius: 'md' } },
    Select: { defaultProps: { radius: 'md' } },
    Modal: {
      // Long dialogs scroll inside themselves, never the page.
      defaultProps: {
        radius: 'lg',
        scrollAreaComponent: ScrollArea.Autosize,
        overlayProps: { backgroundOpacity: 0.25, blur: 4 },
        transitionProps: { transition: 'pop', duration: 180 },
      },
    },
    Drawer: { defaultProps: { overlayProps: { backgroundOpacity: 0.2, blur: 2 }, transitionProps: { duration: 220, timingFunction: 'cubic-bezier(0.2, 0.8, 0.2, 1)' } } },
    Menu: { defaultProps: { radius: 'md', transitionProps: { transition: 'pop-top-right', duration: 140 } } },
    Popover: { defaultProps: { radius: 'md', transitionProps: { transition: 'pop', duration: 140 } } },
    Combobox: { defaultProps: { transitionProps: { transition: 'pop', duration: 120 } } },
    Tooltip: { defaultProps: { withArrow: false, openDelay: 250, transitionProps: { transition: 'fade', duration: 120 } } },
    Notification: { defaultProps: { radius: 'lg' } },
    Tabs: { defaultProps: { variant: 'default' } },
  },
});
}

/** The default look, for places outside the app shell (tests, the public pages). */
export const theme = buildTheme();
