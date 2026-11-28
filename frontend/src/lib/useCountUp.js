import { useEffect, useRef, useState } from 'react';

const still = () =>
  typeof document !== 'undefined' &&
  (document.documentElement.dataset.motion === 'off' || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

/** A number that glides from its previous value to `to` (ease-out, ~0.9 s). Instant when movement is off. */
export function useCountUp(to, { duration = 900, delay = 0 } = {}) {
  const [v, setV] = useState(to ?? 0);
  const from = useRef(0);
  useEffect(() => {
    if (to == null || Number.isNaN(to)) return undefined;
    if (still()) {
      setV(to);
      from.current = to;
      return undefined;
    }
    const start = from.current;
    let raf;
    let t0;
    const step = (t) => {
      t0 ??= t;
      const p = Math.min(1, (t - t0) / duration);
      const val = start + (to - start) * (1 - (1 - p) ** 3);
      setV(val);
      if (p < 1) raf = requestAnimationFrame(step);
      else from.current = to;
    };
    const timer = setTimeout(() => (raf = requestAnimationFrame(step)), delay);
    return () => {
      clearTimeout(timer);
      cancelAnimationFrame(raf);
      from.current = to;
    };
  }, [to, duration, delay]);
  return v;
}
