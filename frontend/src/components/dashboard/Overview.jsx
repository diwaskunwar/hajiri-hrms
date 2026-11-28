import { Badge, Button, Group, Menu, Modal, Paper, Skeleton, Stack, Text, TextInput, UnstyledButton } from '@mantine/core';
import { IconCalendarEvent, IconCheck, IconChevronDown, IconListCheck } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { get } from '../../api/client';
import { useCountUp } from '../../lib/useCountUp';
import { useQuery } from '../../lib/useQuery';
import { ColumnChart, Donut, HBars } from '../charts/Charts';

const RANGES = [
  { value: 'this_week', label: 'This week' },
  { value: 'last_week', label: 'Last week' },
  { value: 'this_month', label: 'This month' },
  { value: 'last_month', label: 'Last month' },
  { value: 'last_3_months', label: 'Last 3 months' },
];

/**
 * The range picker for the page header band: one button with the chosen range, a short menu, and "Custom range…"
 * in a small dialog. Weeks run Sunday to Saturday and months are Nepali (BS) months, decided on the server.
 * value: {range, from?, to?}.
 */
export function RangeSwitch({ value, onChange }) {
  const [custom, setCustom] = useState(false);
  const [from, setFrom] = useState(value.from ?? '');
  const [to, setTo] = useState(value.to ?? '');
  const today = new Date().toISOString().slice(0, 10);
  const label =
    value.range === 'custom' && value.from
      ? `${value.from.slice(5)} → ${value.to.slice(5)}`
      : (RANGES.find((r) => r.value === value.range)?.label ?? 'This month');
  return (
    <>
      <Menu position="bottom-start" width={200} shadow="md">
        <Menu.Target>
          <Button
            variant="default"
            leftSection={<IconCalendarEvent size={16} />}
            rightSection={<IconChevronDown size={14} />}
            aria-label={`Range: ${label}`}
          >
            {label}
          </Button>
        </Menu.Target>
        <Menu.Dropdown>
          {RANGES.map((r) => (
            <Menu.Item
              key={r.value}
              onClick={() => onChange({ range: r.value })}
              rightSection={value.range === r.value ? <IconCheck size={14} /> : null}
            >
              {r.label}
            </Menu.Item>
          ))}
          <Menu.Divider />
          <Menu.Item leftSection={<IconCalendarEvent size={14} />} onClick={() => setCustom(true)}>
            Custom range…
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
      <Modal opened={custom} onClose={() => setCustom(false)} title="Custom range" size="xs" centered>
        <Stack gap="sm">
          <TextInput type="date" label="From" value={from} max={to || today} onChange={(e) => setFrom(e.currentTarget.value)} />
          <TextInput type="date" label="To" value={to} min={from} max={today} onChange={(e) => setTo(e.currentTarget.value)} />
          <Button
            disabled={!from || !to || from > to}
            onClick={() => {
              onChange({ range: 'custom', from, to });
              setCustom(false);
            }}
          >
            Show this range
          </Button>
        </Stack>
      </Modal>
    </>
  );
}

function fmt(n, unit) {
  if (n == null) return '—';
  const v = unit === '%' ? n.toFixed(1) : Math.round(n).toLocaleString('en-IN');
  return v;
}





function ChartCard({ title, hint, children, wide, link }) {
  return (
    <Paper withBorder p="lg" className="hj-card-in" style={wide ? { gridColumn: 'span 2' } : undefined}>
      <Group justify="space-between" mb={4} wrap="nowrap" gap="xs">
        <Text fw={700} truncate>
          {title}
        </Text>
        {link ? (
          <Text component={Link} to={link} size="sm" c="var(--hj-hydro)" fw={600} style={{ flex: 'none' }}>
            Open
          </Text>
        ) : null}
      </Group>
      {hint ? (
        <Text size="sm" c="dimmed" mb="sm">
          {hint}
        </Text>
      ) : null}
      {children}
    </Paper>
  );
}

const short = (iso) => {
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
};


const span = (o) => {
  const f = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  return o.from === o.to ? f(o.from) : `${f(o.from)} – ${f(o.to)}`;
};

/**
 * The overview for HR, executives and managers, grouped so it reads at a glance: Today (the ring), the chosen range
 * (four counters with their change, attendance by day, by department, leave taken) and People (headcount with
 * joiners and leavers). Switching the range keeps the old numbers until the new ones arrive, then they glide.
 */
const TODAY_PARTS = [
  { key: 'onTime', label: 'On time', color: 'var(--mantine-color-green-6)' },
  { key: 'late', label: 'Late', color: 'var(--mantine-color-yellow-6)' },
  { key: 'leave', label: 'On leave', color: 'var(--mantine-color-blue-5)' },
  { key: 'absent', label: 'Absent', color: 'var(--mantine-color-red-5)' },
  { key: 'notIn', label: 'Not in yet', color: 'var(--hj-line-strong)' },
];

/** One number in the summary band: label, big number, and a small change pill (explained on hover). */
function Stat({ label, value, unit, change, goodUp, hint, link, i }) {
  const n = useCountUp(value == null ? null : Number(value), { delay: i * 50 });
  const good = change == null || change === 0 || goodUp === undefined ? null : (change > 0) === goodUp;
  return (
    <UnstyledButton component={Link} to={link} className="hj-stat">
      <span className="hj-stat-label">{label}</span>
      <span className="hj-stat-row">
        <span className="hj-stat-value num">{fmt(n, unit)}</span>
        {unit ? <span className="hj-stat-unit">{unit}</span> : null}
      </span>
      {change != null ? (
        <span className="hj-pill" data-good={good == null ? undefined : String(good)} title={hint}>
          {change > 0 ? '▲' : change < 0 ? '▼' : '•'} {change === 0 ? 'same' : Math.abs(change)}
          {unit === '%' && change ? ' pts' : ''}
        </span>
      ) : (
        <span className="hj-stat-note">{hint}</span>
      )}
    </UnstyledButton>
  );
}

function TodayBar({ t }) {
  const total = TODAY_PARTS.reduce((s, p) => s + (t[p.key] || 0), 0);
  return (
    <div className="hj-today">
      <div className="hj-today-head">
        <Text fw={700} size="sm">
          Today
        </Text>
        <div className="hj-today-legend">
          {TODAY_PARTS.map((p) => (
            <span key={p.key}>
              <span className="hj-dot" style={{ background: p.color }} /> {p.label} <b className="num">{t[p.key] || 0}</b>
            </span>
          ))}
        </div>
      </div>
      <div className="hj-today-bar" role="img" aria-label="Today's attendance">
        {total
          ? TODAY_PARTS.map((p) => (t[p.key] ? <span key={p.key} style={{ flexGrow: t[p.key], background: p.color }} /> : null))
          : <span style={{ flexGrow: 1, background: 'var(--hj-line-soft)' }} />}
      </div>
    </div>
  );
}

/**
 * The overview for HR, executives and managers, in three calm rows: a summary band (six numbers and today's bar),
 * attendance by day with leave taken, then departments with people. Switching the range keeps the old numbers until
 * the new ones arrive, then they glide.
 */
export function Overview({ range }) {
  const q = useQuery(() => get('/dashboard/overview', range), [range.range, range.from, range.to]);
  const [shown, setShown] = useState(null);
  useEffect(() => {
    if (q.data) setShown(q.data);
  }, [q.data]);
  const o = shown;
  if (q.error && !o) return null;   // not for this role: the cards below still show
  if (!o) return <Skeleton h={180} radius={20} />;
  const att = o.attendance;
  const every = att.length > 45 ? 10 : att.length > 20 ? 4 : att.length > 10 ? 2 : 1;
  const k = Object.fromEntries(o.kpis.map((x) => [x.key, x]));
  const came = (o.today.onTime || 0) + (o.today.late || 0);
  const vs = 'Change against the same number of days just before';
  return (
    <div className={`hj-overview${q.loading || q.refreshing ? ' is-updating' : ''}`}>
      <Group justify="space-between" wrap="wrap" gap="xs">
        <Text fw={700}>
          {o.label}{' '}
          <Text span c="dimmed" fw={500} size="sm">
            · {span(o)} · {o.scope === 'team' ? 'your team' : 'everyone'}
          </Text>
        </Text>
        {o.waiting ? (
          <Badge component={Link} to="/approvals" variant="light" color="orange" size="lg" leftSection={<IconListCheck size={14} />} style={{ cursor: 'pointer' }}>
            {o.waiting} waiting for approval
          </Badge>
        ) : null}
      </Group>

      <Paper withBorder className="hj-band hj-card-in">
        <div className="hj-stats-row">
          <Stat i={0} label="People" value={o.people.count} link="/employees" hint={`+${o.people.joined} joined · −${o.people.left} left`} />
          <Stat i={1} label="In today" value={came} unit={`/ ${o.today.expected}`} link="/attendance" hint={`${o.today.late || 0} late`} />
          <Stat i={2} label="Attendance" value={k.rate.value} unit="%" change={k.rate.change} goodUp link={k.rate.link} hint={vs} />
          <Stat i={3} label="Late arrivals" value={k.late.value} change={k.late.change} goodUp={false} link={k.late.link} hint={vs} />
          <Stat i={4} label="Leave days" value={k.leave.value} change={k.leave.change} link={k.leave.link} hint={vs} />
          <Stat i={5} label="Overtime" value={k.overtime.value} unit="h" change={k.overtime.change} link={k.overtime.link} hint={vs} />
        </div>
        <TodayBar t={o.today} />
      </Paper>

      <div className="hj-ov-row hj-ov-row-a">
        <ChartCard title="Attendance by day" hint={o.avgHours ? `${o.avgHours} h worked on average` : 'On time, late, on leave and absent'} link="/attendance">
          <ColumnChart
            key={`att-${o.from}-${o.to}`}
            stacked
            height={220}
            labels={att.map((d, i) => (i % every === 0 ? short(d.date) : ''))}
            series={[
              { key: 'p', label: 'On time', values: att.map((d) => d.present), color: 'var(--mantine-color-green-6)' },
              { key: 'l', label: 'Late', values: att.map((d) => d.late), color: 'var(--mantine-color-yellow-6)' },
              { key: 'v', label: 'On leave', values: att.map((d) => d.leave), color: 'var(--mantine-color-blue-5)' },
              { key: 'a', label: 'Absent', values: att.map((d) => d.absent), color: 'var(--mantine-color-red-5)' },
            ]}
            ariaLabel="Attendance by day"
          />
        </ChartCard>
        <ChartCard title="Leave taken" hint="Approved leave days by type" link="/leave">
          {o.leaveTypes.length ? (
            <Donut data={o.leaveTypes} size={140} centerLabel="days" />
          ) : (
            <Text size="sm" c="dimmed">
              No leave in this range.
            </Text>
          )}
        </ChartCard>
      </div>

      <div className="hj-ov-row hj-ov-row-b">
        <ChartCard title="Attendance by department" hint="Share of working days people came in" link="/employees/structure">
          {o.departments.length ? (
            <HBars data={o.departments.map((d) => ({ label: d.label, value: d.rate ?? 0 }))} format={(v) => `${v}%`} max={6} />
          ) : (
            <Text size="sm" c="dimmed">
              No attendance in this range.
            </Text>
          )}
        </ChartCard>
        <ChartCard title="People" hint={`${o.people.count} working here · joiners and leavers by month`} link="/employees">
          <ColumnChart
            height={180}
            labels={o.headcount.map((m) => m.month)}
            series={[
              { key: 'j', label: 'Joined', values: o.headcount.map((m) => m.joined), color: 'var(--mantine-color-green-6)' },
              { key: 'l', label: 'Left', values: o.headcount.map((m) => m.left), color: 'var(--mantine-color-red-5)' },
            ]}
            ariaLabel="Joiners and leavers by month"
          />
        </ChartCard>
      </div>
    </div>
  );
}
