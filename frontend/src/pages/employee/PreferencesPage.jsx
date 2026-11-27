import { Badge, Box, Button, Group, Paper, SegmentedControl, SimpleGrid, Stack, Switch, Text, UnstyledButton } from '@mantine/core';
import { IconCheck, IconLayoutSidebar } from '@tabler/icons-react';
import { PageHeader } from '../../components/PageHeader';
import { DEFAULT_APPEARANCE, usePreferences } from '../../lib/preferences';
import { THEMES } from '../../theme';

/** A tiny picture of the app in this theme: sidebar rail with its highlight, header band, pastel tiles. */
function Mini({ p, dark }) {
  const canvas = dark ? '#16181d' : p.canvas;
  return (
    <div style={{ display: 'flex', height: 74, borderRadius: 10, overflow: 'hidden', background: canvas, border: '1px solid var(--hj-line-soft)' }}>
      <div style={{ width: 22, background: dark ? p.sideDark : p.side, padding: '8px 4px', display: 'flex', flexDirection: 'column', gap: 4 }}>
        <span style={{ height: 6, borderRadius: 3, background: p.sideActive }} />
        <span style={{ height: 4, borderRadius: 2, background: 'rgba(127,127,127,.35)' }} />
        <span style={{ height: 4, borderRadius: 2, background: 'rgba(127,127,127,.35)' }} />
      </div>
      <div style={{ flex: 1, padding: 6, display: 'flex', flexDirection: 'column', gap: 5 }}>
        <span style={{ height: 22, borderRadius: 6, background: dark ? p.heroDark : p.hero }} />
        <div style={{ display: 'flex', gap: 4, flex: 1 }}>
          {p.tiles.map((c, i) => (
            <span key={i} style={{ flex: 1, borderRadius: 5, background: dark ? ['#34321c', '#19313a', '#2b2547'][i] : c, border: '1px solid rgba(0,0,0,.06)' }} />
          ))}
        </div>
      </div>
    </div>
  );
}

/** One theme to choose: its light and dark look side by side, its name and what it feels like. */
function ThemeCard({ id, t, active, onPick }) {
  return (
    <UnstyledButton onClick={() => onPick(id)} aria-pressed={active} aria-label={`${t.label} theme`} style={{ borderRadius: 18, height: '100%' }}>
      <Paper
        withBorder
        p="sm"
        h="100%"
        style={{ outline: active ? '2.5px solid var(--hj-hydro)' : 'none', outlineOffset: 2 }}
      >
        <Group gap={6} wrap="nowrap" mb="sm">
          <Box style={{ flex: 1 }}>
            <Mini p={t.preview} />
          </Box>
          <Box style={{ flex: 1 }}>
            <Mini p={t.preview} dark />
          </Box>
        </Group>
        <Group justify="space-between" wrap="nowrap">
          <Text size="sm" fw={700}>
            {t.label}
          </Text>
          {active ? <IconCheck size={17} color="var(--hj-hydro)" /> : t.prefers === 'dark' ? <Badge size="xs" variant="light" color="gray">Dark first</Badge> : null}
        </Group>
        <Text size="xs" c="dimmed" fw={500} lineClamp={2}>
          {t.description}
        </Text>
      </Paper>
    </UnstyledButton>
  );
}

function Choice({ label, help, children }) {
  return (
    <Group justify="space-between" wrap="wrap" gap="sm">
      <div style={{ minWidth: 0 }}>
        <Text size="sm" fw={500}>
          {label}
        </Text>
        <Text size="sm" c="dimmed">
          {help}
        </Text>
      </div>
      {children}
    </Group>
  );
}

/** My preferences: how Hajiri looks and how my menu is arranged. Saved on my account, so it follows me to any device. */
export default function PreferencesPage() {
  const { appearance: a, setAppearance, nav } = usePreferences();
  return (
    <Stack gap="md">
      <PageHeader
        title="Appearance & menu"
        subtitle="Make Hajiri comfortable for you. Changes show at once and follow you to any device you sign in on."
        actions={
          <Button variant="subtle" color="gray" onClick={() => setAppearance(DEFAULT_APPEARANCE)}>
            Back to the usual look
          </Button>
        }
      />

      <Paper withBorder p="lg">
        <Text fw={600} mb={4}>
          Theme
        </Text>
        <Text size="sm" c="dimmed" mb="md">
          Each theme has its own sidebar, header and colours, in a light and a dark version (left and right). Choose light or dark below.
        </Text>
        <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} spacing="sm">
          {Object.entries(THEMES).map(([id, t]) => (
            <ThemeCard
              key={id}
              id={id}
              t={t}
              active={a.theme === id}
              onPick={(v) => setAppearance({ theme: v, ...(THEMES[v].prefers ? { scheme: THEMES[v].prefers } : {}) })}
            />
          ))}
        </SimpleGrid>
      </Paper>

      <Paper withBorder p="lg">
        <Stack gap="lg">
          <Choice label="Light or dark" help="Follow device switches with your phone or computer setting.">
            <SegmentedControl
              value={a.scheme}
              onChange={(v) => setAppearance({ scheme: v })}
              data={[
                { value: 'light', label: 'Light' },
                { value: 'dark', label: 'Dark' },
                { value: 'auto', label: 'Follow device' },
              ]}
            />
          </Choice>
          <Choice label="Spacing" help="Compact fits more on the screen.">
            <SegmentedControl
              value={a.density}
              onChange={(v) => setAppearance({ density: v })}
              data={[
                { value: 'comfortable', label: 'Comfortable' },
                { value: 'compact', label: 'Compact' },
              ]}
            />
          </Choice>
          <Choice label="Text size" help="Larger text is easier to read.">
            <SegmentedControl
              value={a.textSize}
              onChange={(v) => setAppearance({ textSize: v })}
              data={[
                { value: 'normal', label: 'Normal' },
                { value: 'large', label: 'Large' },
                { value: 'larger', label: 'Larger' },
              ]}
            />
          </Choice>
          <Choice label="Movement" help="Calm keeps gentle fades only; Off stops all movement.">
            <SegmentedControl
              value={a.motion}
              onChange={(v) => setAppearance({ motion: v })}
              data={[
                { value: 'full', label: 'Full' },
                { value: 'calm', label: 'Calm' },
                { value: 'off', label: 'Off' },
              ]}
            />
          </Choice>
          <Switch
            checked={a.glass}
            onChange={(e) => setAppearance({ glass: e.currentTarget.checked })}
            label="Frosted glass look"
            description="Soft see-through panels and coloured light behind the page. Switch off for plain panels (lighter on older computers)."
          />
        </Stack>
      </Paper>

      <Paper withBorder p="lg">
        <Group justify="space-between" wrap="wrap">
          <div>
            <Text fw={600}>My menu</Text>
            <Text size="sm" c="dimmed">
              Hide what you never use, pin shortcuts to the top and move sections up or down.
            </Text>
            <Group gap={6} mt={6}>
              <Badge variant="light">{nav.pinned.length} pinned</Badge>
              <Badge variant="light" color="gray">
                {nav.hidden.length} hidden
              </Badge>
            </Group>
          </div>
          <Button leftSection={<IconLayoutSidebar size={16} />} onClick={() => window.dispatchEvent(new Event('hj:arrange-menu'))}>
            Arrange my menu
          </Button>
        </Group>
      </Paper>
    </Stack>
  );
}
