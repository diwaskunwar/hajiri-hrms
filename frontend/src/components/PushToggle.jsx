import { Alert, Button, Group, Paper, Switch, Text } from '@mantine/core';
import { IconDeviceMobile } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { del, get, post } from '../api/client';
import { toast } from '../lib/toast';

const supported = () => typeof window !== 'undefined' && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

function keyBytes(b64) {
  const pad = '='.repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

async function registration() {
  return (await navigator.serviceWorker.getRegistration('/')) ?? navigator.serviceWorker.register('/sw.js');
}

/** "Alerts on this device": turns Web Push on or off for this phone or computer. */
export function PushToggle() {
  const [on, setOn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(supported() && Notification.permission === 'denied');
  useEffect(() => {
    if (!supported()) return;
    registration()
      .then((r) => r.pushManager.getSubscription())
      .then((s) => setOn(!!s))
      .catch(() => undefined);
  }, []);
  if (!supported()) {
    return (
      <Text size="xs" c="dimmed">
        This browser cannot show alerts. On iPhone, add Hajiri to the home screen first (Share, then Add to Home Screen).
      </Text>
    );
  }
  const turnOn = async () => {
    const perm = await Notification.requestPermission();
    if (perm !== 'granted') {
      setBlocked(perm === 'denied');
      throw new Error('Alerts were not allowed. Allow notifications for this site in your browser settings.');
    }
    const { publicKey } = await get('/push');
    const reg = await registration();
    await navigator.serviceWorker.ready;
    const sub = (await reg.pushManager.getSubscription()) ?? (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(publicKey) }));
    await post('/push', sub.toJSON());
  };
  const turnOff = async () => {
    const reg = await registration();
    const sub = await reg.pushManager.getSubscription();
    if (sub) {
      await del('/push', { endpoint: sub.endpoint });
      await sub.unsubscribe();
    }
  };
  const toggle = async (want) => {
    setBusy(true);
    try {
      if (want) {
        await turnOn();
        toast.ok('Alerts are on for this device.');
      } else {
        await turnOff();
        toast.ok('Alerts are off for this device.');
      }
      setOn(want);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Paper withBorder radius="md" p="sm">
      <Group justify="space-between" wrap="nowrap">
        <Group gap="xs" wrap="nowrap">
          <IconDeviceMobile size={18} />
          <div>
            <Text size="sm" fw={500}>
              Alerts on this device
            </Text>
            <Text size="xs" c="dimmed">
              Get your notifications on this phone or computer, even when Hajiri is closed.
            </Text>
          </div>
        </Group>
        <Group gap="xs" wrap="nowrap">
          {on ? (
            <Button size="compact-xs" variant="subtle" onClick={() => post('/push/test').then(() => toast.ok('Test alert sent.')).catch((e) => toast.err(e))}>
              Send a test
            </Button>
          ) : null}
          <Switch checked={on} disabled={busy} onChange={(e) => toggle(e.currentTarget.checked)} aria-label="Alerts on this device" />
        </Group>
      </Group>
      {blocked ? (
        <Alert mt="xs" color="yellow" variant="light" p="xs">
          Alerts are blocked for this site. Allow them in your browser settings, then try again.
        </Alert>
      ) : null}
    </Paper>
  );
}
