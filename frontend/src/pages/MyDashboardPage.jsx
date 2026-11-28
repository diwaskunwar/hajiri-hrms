import { ActionIcon, Alert, Anchor, Box, Button, Checkbox, Drawer, Group, Paper, SimpleGrid, Stack, Text, UnstyledButton } from '@mantine/core';
import {
  IconAdjustments,
  IconArrowDown,
  IconArrowUp,
  IconBuildingSkyscraper,
  IconCash,
  IconChartBar,
  IconChevronRight,
  IconId,
  IconUser,
  IconUsersGroup,
} from '@tabler/icons-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { insightsApi } from '../api/dashboardCards';
import { useAuth } from '../auth/AuthProvider';
import { ColumnChart, Donut, HBars, LineChart } from '../components/charts/Charts';
import { InboxCard } from '../components/InboxCard';
import { Overview, RangeSwitch } from '../components/dashboard/Overview';
import { PageHeader } from '../components/PageHeader';
import { toast } from '../lib/toast';
import { useQuery } from '../lib/useQuery';

/** Each person's own dashboard: the cards they chose, each opening the full page behind it. */
const RANGE_KEY = 'hj-dash-range2';
// Cards the overview already shows: hidden from "Your cards" while the overview is on screen.
const IN_OVERVIEW = new Set(['attendance_rate', 'daily_attendance', 'attendance_trend', 'headcount_trend', 'departments',
  'leave_types', 'team_today', 'headcount', 'approvals', 'on_leave_today', 'late_today', 'overtime']);
const GROUP_TITLE = { Me: 'Mine', Team: 'My team', HR: 'People & HR', Pay: 'Pay', Business: 'Business' };

export default function MyDashboardPage() {
  const { user, hasRole } = useAuth();
  const [editing, setEditing] = useState(false);
  const [range, setRange] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem(RANGE_KEY)) || { range: 'this_month' };
    } catch {
      return { range: 'this_month' };
    }
  });
  const pickRange = (v) => {
    setRange(v);
    try {
      localStorage.setItem(RANGE_KEY, JSON.stringify(v));
    } catch {
      /* remembered for this visit only */
    }
  };
  const staff = hasRole('hr', 'executive', 'manager', 'attendance_admin');
  const first = user?.name && !user.name.includes('@') ? user.name.split(' ')[0] : null;
  return (
    <Stack gap={32}>
      <PageHeader
        title={first ? `Hello, ${first}` : 'My dashboard'}
        subtitle={staff ? 'Your people at a glance. Tap any number or chart for the details.' : 'Your numbers at a glance. Click a card to see the details.'}
        actions={
          staff ? (
            <RangeSwitch value={range} onChange={pickRange} />
          ) : (
            <Button variant="default" leftSection={<IconAdjustments size={16} />} onClick={() => setEditing(true)}>
              Choose cards
            </Button>
          )
        }
      />
      {staff ? <Overview range={range} /> : null}
      <InboxCard />
      <DashboardCards editing={editing} onEditing={setEditing} title={staff ? 'Your cards' : undefined} hide={staff ? IN_OVERVIEW : null} />
      <SentToMe />
    </Stack>
  );
}

/** The person's chosen cards in a grid, with the "choose cards" drawer. Used on My dashboard and the employee Home. */
export function DashboardCards({ editing, onEditing, title, hide }) {
  const q = useQuery(() => insightsApi.cards(), []);
  const [ownEditing, setOwnEditing] = useState(false);
  const open = editing ?? ownEditing;
  const setOpen = onEditing ?? setOwnEditing;
  const d = q.data;
  return (
    <Stack gap="sm">
      {title ? (
        <Group justify="space-between">
          <Text fw={600}>{title}</Text>
          <Button size="xs" variant="subtle" leftSection={<IconAdjustments size={14} />} onClick={() => setOpen(true)}>
            Choose cards
          </Button>
        </Group>
      ) : null}
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {d ? (
        d.chosen.length ? (
          (() => {
            const shownKeys = d.chosen.filter((k) => !hide || !hide.has(k));
            const groups = [];
            for (const k of shownKeys) {
              const g = d.available.find((a) => a.key === k)?.group ?? 'Other';
              let row = groups.find((x) => x.g === g);
              if (!row) groups.push((row = { g, keys: [] }));
              row.keys.push(k);
            }
            if (!groups.length)
              return (
                <Text size="sm" c="dimmed">
                  Everything you chose is in the overview above. Press “Choose cards” to add more.
                </Text>
              );
            let n = 0;
            return groups.map(({ g, keys }) => (
              <div key={g} className="hj-card-group">
                {hide ? <div className="hj-card-group-title">{GROUP_TITLE[g] ?? g}</div> : null}
                <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} style={{ gridAutoFlow: 'row dense' }}>
                  {keys.map((k) => {
                    const meta = d.available.find((a) => a.key === k);
                    const i = n++;
                    return (
                      <Box
                        key={k}
                        style={{ ...(meta?.wide ? { gridColumn: 'span 2' } : {}), animationDelay: `${Math.min(i, 10) * 35}ms` }}
                        className={`hj-card-in${meta?.wide ? ' hj-wide-card' : ''}`}
                      >
                        <CardTile meta={meta} data={d.cards[k]} tone={(i % 5) + 1} />
                      </Box>
                    );
                  })}
                </SimpleGrid>
              </div>
            ));
          })()
        ) : (
          <Paper withBorder radius="md" p="xl" ta="center">
            <Text c="dimmed">No cards chosen. Press “Choose cards” to add some.</Text>
          </Paper>
        )
      ) : null}
      {open && d ? (
        <ChooseDrawer
          d={d}
          onClose={() => setOpen(false)}
          onSaved={(next) => {
            q.setData(next);
            setOpen(false);
          }}
        />
      ) : null}
    </Stack>
  );
}

function SentToMe() {
  const q = useQuery(() => insightsApi.sentToMe(), []);
  const list = q.data?.reports ?? [];
  if (!list.length) return null;
  return (
    <Paper withBorder radius="md" p="md">
      <Text size="sm" fw={600} mb="xs">
        Reports sent to me
      </Text>
      <Stack gap={6}>
        {list.map((r) => (
          <Group key={r.id} justify="space-between">
            <Text size="sm">
              {r.name}{' '}
              <Text span size="xs" c="dimmed">
                {r.when.toLowerCase()}
              </Text>
            </Text>
            <Button size="compact-xs" variant="light" onClick={() => insightsApi.scheduleFile(r.id, `${r.name}.csv`).catch((e) => toast.err(e))}>
              Download latest
            </Button>
          </Group>
        ))}
      </Stack>
    </Paper>
  );
}

function CardChart({ chart }) {
  if (chart.type === 'donut') return chart.data.length ? <Donut data={chart.data} size={130} /> : <Text size="xs" c="dimmed">No data yet</Text>;
  if (chart.type === 'bars') return chart.data.length ? <HBars data={chart.data} max={6} /> : <Text size="xs" c="dimmed">No data yet</Text>;
  if (!chart.labels?.length) return <Text size="xs" c="dimmed">No data yet</Text>;
  if (chart.type === 'line') return <LineChart labels={chart.labels} series={chart.series} height={160} suffix={chart.suffix ?? ''} />;
  return <ColumnChart labels={chart.labels} series={chart.series} height={160} money={!!chart.money} />;
}

const GROUP_COLOR = { Me: 'blue', Team: 'teal', HR: 'grape', Pay: 'orange', Business: 'indigo' };
const GROUP_ICON = { Me: IconUser, Team: IconUsersGroup, HR: IconId, Pay: IconCash, Business: IconBuildingSkyscraper };

/** A plain number card: a pastel tile with the area's icon, the number large, and an arrow when it opens a page. */
function NumberTile({ meta, data, tone }) {
  const Ico = GROUP_ICON[meta.group] ?? IconChartBar;
  return (
    <div className="hj-tile" data-tone={tone}>
      <Group justify="space-between" align="flex-start" wrap="nowrap" mb="md">
        <span className="hj-tile-chip">
          <Ico size={20} stroke={1.8} />
        </span>
        <Text size="xs" fw={700} c="dimmed">
          {meta.group}
        </Text>
      </Group>
      <div className="hj-tile-label">{meta.title}</div>
      <Group justify="space-between" align="flex-end" wrap="nowrap" mt={4} gap="xs">
        <div style={{ minWidth: 0 }}>
          <Group gap={8} align="baseline" wrap="nowrap">
            <span className="hj-tile-value">{data.error ? '—' : data.value}</span>
            <Text size="sm" fw={500} c="dimmed" truncate>
              {data.error ? 'could not load' : data.label}
            </Text>
          </Group>
          {data.detail ? (
            <Text size="xs" fw={500} c="dimmed" mt={4}>
              {data.detail}
            </Text>
          ) : null}
        </div>
        {data.link ? (
          <span className="hj-tile-go" aria-hidden>
            <IconChevronRight size={15} stroke={2} />
          </span>
        ) : null}
      </Group>
    </div>
  );
}

function CardTile({ meta, data, tone = 1 }) {
  if (!meta || !data) return null;
  if (!data.chart && !data.items?.length) {
    const tile = <NumberTile meta={meta} data={data} tone={tone} />;
    return data.link ? (
      <UnstyledButton component={Link} to={data.link} aria-label={meta.title} style={{ display: 'block', height: '100%' }}>
        {tile}
      </UnstyledButton>
    ) : (
      tile
    );
  }
  const color = GROUP_COLOR[meta.group] ?? 'gray';
  const body = (
    <Paper
      withBorder
      radius="md"
      p="md"
      h="100%"
      style={{ cursor: data.link ? 'pointer' : 'default' }}
    >
      <Group justify="space-between" wrap="nowrap" mb={4}>
        <Group gap={6} wrap="nowrap">
          <Text size="11px" fw={700} tt="uppercase" c={`${color}.8`} style={{ letterSpacing: '0.08em' }}>
            {meta.group}
          </Text>
          <Text size="sm" fw={600}>
            {meta.title}
          </Text>
        </Group>
        {data.link ? <IconChevronRight size={16} color="var(--mantine-color-dimmed)" /> : null}
      </Group>
      {data.error ? (
        <Text size="sm" c="dimmed">
          Could not load right now.
        </Text>
      ) : (
        <>
          <Group gap={8} align="baseline" wrap="nowrap">
            <Text fw={700} fz={28} lh={1.1}>
              {data.value}
            </Text>
            <Text size="sm" c="dimmed">
              {data.label}
            </Text>
          </Group>
          {data.detail ? (
            <Text size="xs" c="dimmed" mt={4}>
              {data.detail}
            </Text>
          ) : null}
          {data.chart ? (
            <Box mt="sm" onClick={(e) => e.preventDefault()}>
              <CardChart chart={data.chart} />
            </Box>
          ) : null}
          {data.items?.length ? (
            <Stack gap={2} mt="xs">
              {data.items.map((it, i) => (
                <Group key={i} justify="space-between" wrap="nowrap" gap="xs">
                  <Text size="xs" truncate>
                    {it.link ? (
                      <Anchor component={Link} to={it.link} inherit onClick={(e) => e.stopPropagation()}>
                        {it.label}
                      </Anchor>
                    ) : (
                      it.label
                    )}
                  </Text>
                  <Text size="xs" c="dimmed" style={{ flex: 'none' }}>
                    {it.value}
                  </Text>
                </Group>
              ))}
            </Stack>
          ) : null}
        </>
      )}
    </Paper>
  );
  return data.link ? (
    <UnstyledButton component={Link} to={data.link} aria-label={meta.title} style={{ display: 'block' }}>
      {body}
    </UnstyledButton>
  ) : (
    body
  );
}

function ChooseDrawer({ d, onClose, onSaved }) {
  const [keys, setKeys] = useState(d.chosen);
  const [busy, setBusy] = useState(false);
  const groups = [...new Set(d.available.map((a) => a.group))];
  const toggle = (k, on) => setKeys((x) => (on ? [...x, k] : x.filter((y) => y !== k)));
  const move = (k, by) =>
    setKeys((x) => {
      const i = x.indexOf(k);
      const j = i + by;
      if (j < 0 || j >= x.length) return x;
      const y = [...x];
      [y[i], y[j]] = [y[j], y[i]];
      return y;
    });
  const save = async (fn) => {
    setBusy(true);
    try {
      onSaved(await fn());
      toast.ok('Your dashboard is updated.');
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  const title = (k) => d.available.find((a) => a.key === k)?.title ?? k;
  return (
    <Drawer opened onClose={onClose} position="right" title="Choose your cards" size="md">
      <Stack>
        <Text size="sm" c="dimmed">
          Tick the cards you want to see. Only cards that fit your job are listed.
        </Text>
        {groups.map((g) => (
          <Stack key={g} gap={6}>
            <Text size="xs" fw={700} c="dimmed" tt="uppercase">
              {g}
            </Text>
            {d.available
              .filter((a) => a.group === g)
              .map((a) => (
                <Checkbox
                  key={a.key}
                  label={a.title}
                  description={a.description}
                  checked={keys.includes(a.key)}
                  onChange={(e) => toggle(a.key, e.currentTarget.checked)}
                />
              ))}
          </Stack>
        ))}
        {keys.length > 1 ? (
          <Stack gap={4}>
            <Text size="xs" fw={700} c="dimmed" tt="uppercase">
              Order
            </Text>
            {keys.map((k, i) => (
              <Group key={k} justify="space-between">
                <Text size="sm">
                  {i + 1}. {title(k)}
                </Text>
                <Group gap={2}>
                  <ActionIcon variant="subtle" size="sm" aria-label={`Move ${title(k)} up`} disabled={i === 0} onClick={() => move(k, -1)}>
                    <IconArrowUp size={14} />
                  </ActionIcon>
                  <ActionIcon
                    variant="subtle"
                    size="sm"
                    aria-label={`Move ${title(k)} down`}
                    disabled={i === keys.length - 1}
                    onClick={() => move(k, 1)}
                  >
                    <IconArrowDown size={14} />
                  </ActionIcon>
                </Group>
              </Group>
            ))}
          </Stack>
        ) : null}
        <Group justify="space-between">
          <Button variant="subtle" color="gray" loading={busy} onClick={() => save(() => insightsApi.resetCards())}>
            Back to the usual cards
          </Button>
          <Button loading={busy} onClick={() => save(() => insightsApi.saveCards(keys))}>
            Save
          </Button>
        </Group>
      </Stack>
    </Drawer>
  );
}
