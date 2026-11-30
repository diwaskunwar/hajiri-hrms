import { Group } from '@mantine/core';
import { useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';

/*
 * Filters that stay in view. A page puts its search box, status switch and other filters in <PageToolbar>; they are
 * drawn inside the top board (the page header, which stays pinned while the page scrolls), so they never scroll away.
 * The header owns one slot (heroSlotRef); when there is no header on screen, the toolbar shows in place instead.
 */
let node = null;
const listeners = new Set();
const subscribe = (fn) => {
  listeners.add(fn);
  return () => listeners.delete(fn);
};

/** Ref callback for the header's slot. */
export function heroSlotRef(el) {
  if (node === el) return;
  node = el;
  listeners.forEach((fn) => fn());
}

/** `end` pushes this group to the right of the board (the page's buttons), after the filters. */
export function PageToolbar({ children, gap = 'sm', end = false }) {
  const slot = useSyncExternalStore(subscribe, () => node);
  const bar = (
    <Group gap={gap} wrap="wrap" className="hj-toolbar" data-end={end || undefined}>
      {children}
    </Group>
  );
  return slot ? createPortal(bar, slot) : bar;
}
