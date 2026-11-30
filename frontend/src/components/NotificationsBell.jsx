import {
  ActionIcon,
  Anchor,
  Button,
  Group,
  Indicator,
  Popover,
  ScrollArea,
  Skeleton,
  Stack,
  Text,
  Tooltip,
  UnstyledButton,
} from '@mantine/core';
import { IconBell, IconChecks } from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { notifications as nApi } from '../api';
import { relativeTime } from '../lib/format';
import { toast } from '../lib/toast';

/*
 * The bell opens a small panel with the latest notifications, so reading one never leaves the page you are on.
 * Clicking a row marks it read (at once, saved in the background) and follows its link. "See all" opens the full
 * page, which also has the phone notification switch.
 */
export function NotificationsBell({ unread, onUnread }) {
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(null);

  const load = async () => {
    try {
      const r = await nApi.list({ limit: 15 });
      setRows(r.notifications ?? []);
      onUnread?.(r.unread ?? 0);
    } catch (e) {
      setRows((rs) => rs ?? []);
      toast.err(e, 'Could not load notifications');
    }
  };

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) void load();
  };

  const pick = (n) => {
    if (!n.read_at) {
      setRows((rs) => rs.map((x) => (x.id === n.id ? { ...x, read_at: new Date().toISOString() } : x)));
      onUnread?.(Math.max(0, unread - 1));
      nApi.read(n.id).catch(() => {});
    }
    if (n.link) {
      setOpen(false);
      nav(n.link);
    }
  };

  const readAll = async () => {
    const before = rows;
    setRows((rs) => rs?.map((x) => ({ ...x, read_at: x.read_at ?? new Date().toISOString() })) ?? rs);
    onUnread?.(0);
    try {
      await nApi.readAll();
    } catch (e) {
      setRows(before);
      void load();
      toast.err(e, 'Could not mark as read');
    }
  };

  return (
    <Popover opened={open} onChange={setOpen} position="bottom-start" width={340} shadow="lg" withinPortal>
      <Popover.Target>
        <Tooltip label="Notifications" disabled={open}>
          <Indicator disabled={!unread} size={8} offset={6} color="red">
            <ActionIcon variant="subtle" color="gray" onClick={toggle} aria-label="Notifications" aria-expanded={open}>
              <IconBell size={18} stroke={1.6} />
            </ActionIcon>
          </Indicator>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown p={0} className="hj-notif" role="dialog" aria-label="Notifications">
        <Group justify="space-between" px="md" py={10} className="hj-notif-head">
          <Text fw={700} size="sm">
            Notifications{unread ? ` · ${unread} new` : ''}
          </Text>
          <Button
            size="compact-xs"
            variant="subtle"
            leftSection={<IconChecks size={14} stroke={1.6} />}
            disabled={!unread}
            onClick={readAll}
          >
            Mark all as read
          </Button>
        </Group>
        <ScrollArea.Autosize mah="min(60dvh, 420px)" type="scroll">
          {rows === null ? (
            <Stack gap={10} p="md">
              {[0, 1, 2].map((i) => (
                <div key={i}>
                  <Skeleton h={12} w="70%" mb={6} />
                  <Skeleton h={10} w="90%" />
                </div>
              ))}
            </Stack>
          ) : rows.length === 0 ? (
            <Stack gap={4} align="center" py="xl" px="md">
              <IconBell size={22} stroke={1.6} color="var(--hj-muted)" />
              <Text size="sm" c="dimmed">
                You are all caught up.
              </Text>
            </Stack>
          ) : (
            rows.map((n) => (
              <UnstyledButton key={n.id} w="100%" px="md" py={9} onClick={() => pick(n)} className="hj-notif-row">
                <Group wrap="nowrap" align="flex-start" gap={10}>
                  <span
                    className="hj-dot"
                    aria-label={n.read_at ? undefined : 'Unread'}
                    style={{ marginTop: 7, background: n.read_at ? 'transparent' : 'var(--hj-hydro)' }}
                  />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Group justify="space-between" wrap="nowrap" gap={8}>
                      <Text size="sm" fw={n.read_at ? 500 : 700} truncate>
                        {n.title}
                      </Text>
                      <Text size="xs" c="dimmed" style={{ flex: 'none' }}>
                        {relativeTime(n.created_at)}
                      </Text>
                    </Group>
                    {n.body ? (
                      <Text size="xs" c="dimmed" lineClamp={2}>
                        {n.body}
                      </Text>
                    ) : null}
                  </div>
                </Group>
              </UnstyledButton>
            ))
          )}
        </ScrollArea.Autosize>
        <Group justify="center" py={8} className="hj-notif-foot">
          <Anchor component={Link} to="/me/notifications" size="xs" fw={600} onClick={() => setOpen(false)}>
            See all and phone notifications
          </Anchor>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}
