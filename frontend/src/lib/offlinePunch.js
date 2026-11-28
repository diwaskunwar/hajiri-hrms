import { useEffect, useState } from 'react';
import { punch as punchApi, regularisation as regApi } from '../api';
import { ApiError } from '../api/client';
import { fmtTime, todayNpt } from './format';

/**
 * Clock-ins made without a connection, kept on this device and sent once back online. First as a real clock-in with
 * the phone's time (marked "Offline" for HR to check; the server accepts it up to 72 hours old). When the server
 * cannot take it that way (too old, a work-from-home photo needed, ...), it is sent as a missed-punch correction for
 * the manager to approve, as before.
 */
const KEY = 'hajiri.offlinePunches';
const EVENT = 'hajiri:offline-punches';

export function queuedPunches(userId) {
  try {
    const all = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return Array.isArray(all) ? all.filter((p) => !userId || p.userId === userId) : [];
  } catch {
    return [];
  }
}

function save(list) {
  localStorage.setItem(KEY, JSON.stringify(list));
  window.dispatchEvent(new Event(EVENT));
}

export function queueOfflinePunch(userId, direction) {
  const p = { id: crypto.randomUUID(), direction, at: new Date().toISOString(), localDate: todayNpt(), userId };
  save([...queuedPunches(), p].slice(-20));
  return p;
}

export function isOfflineError(e) {
  return e instanceof ApiError && e.status === 0;
}

/**
 * Send what is waiting. Returns how many were sent and the ones the server refused (they are dropped with the reason;
 * a network failure keeps them for the next try).
 */
export async function flushOfflinePunches(userId) {
  let sent = 0;
  const refused = [];
  for (const p of queuedPunches(userId)) {
    try {
      await punchApi.create({ direction: p.direction, clientTime: p.at, idempotencyKey: p.id, source: 'web', offline: true });
      sent++;
      save(queuedPunches().filter((x) => x.id !== p.id));
      continue;
    } catch (e) {
      if (isOfflineError(e)) break;
      // Not accepted as a clock-in: fall through to a correction request below.
    }
    try {
      await regApi.create({
        localDate: p.localDate,
        kind: 'missed_punch',
        punchTime: p.at,
        punchDirection: p.direction,
        reason: `Clocked ${p.direction} at ${fmtTime(p.at)} while offline (time from my phone); sent automatically when the connection came back.`,
      });
      sent++;
      save(queuedPunches().filter((x) => x.id !== p.id));
    } catch (e) {
      if (isOfflineError(e)) break;
      refused.push({ punch: p, message: e instanceof Error ? e.message : 'refused' });
      save(queuedPunches().filter((x) => x.id !== p.id));
    }
  }
  return { sent, refused };
}

export function useOnline() {
  const [online, setOnline] = useState(typeof navigator === 'undefined' ? true : navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
    };
  }, []);
  return online;
}

export function useQueuedPunches(userId) {
  const [list, setList] = useState(() => queuedPunches(userId));
  useEffect(() => {
    const update = () => setList(queuedPunches(userId));
    update();
    window.addEventListener(EVENT, update);
    window.addEventListener('storage', update);
    return () => {
      window.removeEventListener(EVENT, update);
      window.removeEventListener('storage', update);
    };
  }, [userId]);
  return list;
}
