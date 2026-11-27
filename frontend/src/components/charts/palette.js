import { useComputedColorScheme } from '@mantine/core';

/**
 * Chart colours. Series identity uses a fixed categorical order (never cycled); slot 1 is the theme's own colour so
 * single-series charts match the chosen theme. The rest are the soft "Sage & Sand" family (quiet blue, apricot,
 * lavender, honey, rose, lagoon, clay), distinct from each other but never loud. Dark mode uses lighter steps.
 */
const LIGHT = ['var(--mantine-primary-color-filled)', '#4472a8', '#dc7530', '#7b63b0', '#d69a1c', '#b74e71', '#2b8f99', '#b14d3f'];
const DARK = ['var(--mantine-primary-color-filled)', '#8aaed3', '#eaa26f', '#b2a1d6', '#eabf57', '#de93aa', '#76c5cc', '#df9286'];

export function useVizColors() {
  const dark = useComputedColorScheme('light') === 'dark';
  return {
    series: dark ? DARK : LIGHT,
    grid: 'var(--hj-line-soft)',
    axis: 'var(--hj-line)',
    text: 'var(--mantine-color-text)',
    muted: 'var(--hj-muted)',
    surface: 'var(--hj-surface)',
  };
}

/** Compact axis numbers: 1.2K, 3.4L (lakh) and 1.1Cr (crore) for rupee amounts. */
export function compact(n, money = false) {
  const a = Math.abs(n);
  if (money) {
    if (a >= 1e7) return `${(n / 1e7).toFixed(a >= 1e8 ? 0 : 1)}Cr`;
    if (a >= 1e5) return `${(n / 1e5).toFixed(a >= 1e6 ? 0 : 1)}L`;
    if (a >= 1e3) return `${(n / 1e3).toFixed(0)}K`;
    return String(Math.round(n));
  }
  if (a >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (a >= 1e4) return `${(n / 1e3).toFixed(0)}K`;
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

/** A "nice" axis maximum and three evenly spaced ticks above zero. */
export function niceScale(max) {
  if (!(max > 0)) return { top: 1, ticks: [0, 1] };
  const raw = max / 4;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? raw;
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let t = 0; t <= top + step / 2; t += step) ticks.push(Math.round(t * 1000) / 1000);
  return { top, ticks };
}
