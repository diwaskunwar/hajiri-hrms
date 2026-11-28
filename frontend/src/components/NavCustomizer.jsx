import { ActionIcon, Badge, Box, Button, Drawer, Group, Stack, Text, Tooltip } from '@mantine/core';
import { IconArrowDown, IconArrowUp, IconEye, IconEyeOff, IconPin, IconPinFilled } from '@tabler/icons-react';
import { usePreferences } from '../lib/preferences';

const MAX_PINS = 12;

/**
 * "Arrange my menu": each person tidies their own sidebar. Hide what they never use, pin up to 12 shortcuts to the
 * top, and move whole sections up or down. Only their own menu changes; hidden pages still open from search (⌘K).
 */
export function NavCustomizer({ opened, onClose, groups }) {
  const { nav, setNav, resetNav } = usePreferences();
  const hidden = new Set(nav.hidden);
  const pinned = nav.pinned;
  const ids = groups.map((g) => g.id);
  const order = [...nav.sectionOrder.filter((id) => ids.includes(id)), ...ids.filter((id) => !nav.sectionOrder.includes(id))];
  const sorted = [...groups].sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id));

  const toggleHidden = (to) =>
    setNav((n) => ({ hidden: n.hidden.includes(to) ? n.hidden.filter((x) => x !== to) : [...n.hidden, to] }));
  const togglePin = (to) =>
    setNav((n) => ({
      pinned: n.pinned.includes(to) ? n.pinned.filter((x) => x !== to) : n.pinned.length >= MAX_PINS ? n.pinned : [...n.pinned, to],
    }));
  const move = (id, by) => {
    const next = [...order];
    const i = next.indexOf(id);
    const j = i + by;
    if (j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j], next[i]];
    setNav({ sectionOrder: next });
  };

  const row = (to, label, Ico, sub = false, parentHidden = false) => {
    const off = hidden.has(to) || parentHidden;
    const pin = pinned.includes(to);
    return (
      <Group key={to + label} justify="space-between" wrap="nowrap" gap="xs" py={4} pl={sub ? 30 : 4} pr={4} style={{ opacity: off ? 0.5 : 1 }}>
        <Group gap={8} wrap="nowrap" style={{ minWidth: 0 }}>
          {Ico && !sub ? <Ico size={16} stroke={1.6} /> : null}
          <Text size="sm" truncate fw={sub ? 400 : 500}>
            {label}
          </Text>
        </Group>
        <Group gap={2} wrap="nowrap">
          <Tooltip label={pin ? 'Remove from shortcuts' : pinned.length >= MAX_PINS ? `At most ${MAX_PINS} shortcuts` : 'Pin to my shortcuts'}>
            <ActionIcon
              variant="subtle"
              color={pin ? 'brand' : 'gray'}
              onClick={() => togglePin(to)}
              aria-label={`${pin ? 'Unpin' : 'Pin'} ${label}`}
              aria-pressed={pin}
            >
              {pin ? <IconPinFilled size={15} /> : <IconPin size={15} />}
            </ActionIcon>
          </Tooltip>
          {parentHidden ? null : (
            <Tooltip label={off ? 'Show in my menu' : 'Hide from my menu'}>
              <ActionIcon variant="subtle" color="gray" onClick={() => toggleHidden(to)} aria-label={`${off ? 'Show' : 'Hide'} ${label}`} aria-pressed={off}>
                {off ? <IconEyeOff size={15} /> : <IconEye size={15} />}
              </ActionIcon>
            </Tooltip>
          )}
        </Group>
      </Group>
    );
  };

  return (
    <Drawer opened={opened} onClose={onClose} title="Arrange my menu" position="right" size={400}>
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          Only your menu changes. Hidden pages still open from search (⌘K) or a link. Pinned pages show at the top
          under “My shortcuts”.
        </Text>
        <Group justify="space-between">
          <Badge variant="light">
            {pinned.length} of {MAX_PINS} shortcuts
          </Badge>
          <Button size="xs" variant="subtle" color="gray" onClick={resetNav}>
            Back to the usual menu
          </Button>
        </Group>
        {sorted.map((g, gi) => (
          <Box key={g.id} style={{ border: '1px solid var(--hj-line-soft)', borderRadius: 12 }} p={8}>
            <Group justify="space-between" mb={4} px={4}>
              <Text size="xs" fw={700} tt="uppercase" c="dimmed" style={{ letterSpacing: '0.08em' }}>
                {g.title}
              </Text>
              <Group gap={2}>
                <ActionIcon variant="subtle" color="gray" size="sm" disabled={gi === 0} onClick={() => move(g.id, -1)} aria-label={`Move ${g.title} up`}>
                  <IconArrowUp size={14} />
                </ActionIcon>
                <ActionIcon
                  variant="subtle"
                  color="gray"
                  size="sm"
                  disabled={gi === sorted.length - 1}
                  onClick={() => move(g.id, 1)}
                  aria-label={`Move ${g.title} down`}
                >
                  <IconArrowDown size={14} />
                </ActionIcon>
              </Group>
            </Group>
            {g.items.map((i) =>
              i.children && i.children.length > 1 ? (
                <Box key={i.to}>
                  {row(i.to, i.label, i.icon)}
                  {i.children.filter((c) => c.to !== i.to).map((c) => row(c.to, c.label, null, true, hidden.has(i.to)))}
                </Box>
              ) : (
                row(i.to, i.label, i.icon)
              ),
            )}
          </Box>
        ))}
      </Stack>
    </Drawer>
  );
}
