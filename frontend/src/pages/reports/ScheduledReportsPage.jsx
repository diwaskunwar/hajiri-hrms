import { Alert, Badge, Button, Group, Modal, MultiSelect, Paper, Select, Stack, Switch, Table, Text } from '@mantine/core';
import { IconDownload, IconPlus, IconSend, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { insightsApi } from '../../api/dashboardCards';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { fmtDate, relativeTime } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'].map((label, i) => ({
  value: String(i),
  label,
}));

/** Saved reports sent automatically to chosen people. */
export default function ScheduledReportsPage() {
  const q = useQuery(() => insightsApi.schedules(), []);
  const [edit, setEdit] = useState(null);
  const [busy, setBusy] = useState(null);
  const d = q.data;
  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      const r = await fn();
      if (r?.schedules) q.setData(r);
      if (ok) toast.ok(typeof ok === 'function' ? ok(r) : ok);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };
  return (
    <Stack gap="md">
      <SectionTitle
        hint="Pick a ready-made report or one you built, how often, and who gets it. Each time they get a notification with the latest copy to download."
        actions={
          <Button size="xs" leftSection={<IconPlus size={14} />} disabled={!d} onClick={() => setEdit({})}>
            Send a report regularly
          </Button>
        }
      >
        Scheduled reports
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {d && !d.schedules.length ? (
        <EmptyState
          title="Nothing scheduled yet"
          hint="For example: daily attendance to branch managers every morning, or headcount to the managing director on the last day of each month."
        />
      ) : null}
      {d?.schedules.length ? (
        <Paper withBorder radius="md">
          <Table verticalSpacing="sm">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Report</Table.Th>
                <Table.Th>When</Table.Th>
                <Table.Th>Sent to</Table.Th>
                <Table.Th>Last sent</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {d.schedules.map((s) => (
                <Table.Tr key={s.id} style={{ opacity: s.active ? 1 : 0.55 }}>
                  <Table.Td>
                    <Text size="sm" fw={500} style={{ cursor: 'pointer' }} onClick={() => setEdit(s)}>
                      {s.report}
                    </Text>
                    {s.readyMade ? (
                      <Badge size="xs" color="blue" variant="light" mr={4}>
                        ready-made
                      </Badge>
                    ) : null}
                    {!s.active ? (
                      <Badge size="xs" color="gray" variant="light">
                        paused
                      </Badge>
                    ) : null}
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{s.when}</Text>
                    <Text size="xs" c="dimmed">
                      next {fmtDate(s.nextRunOn)}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{s.recipients.map((r) => r.name).join(', ')}</Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{s.lastRunAt ? relativeTime(s.lastRunAt) : 'Not yet'}</Text>
                    {s.lastError ? (
                      <Text size="xs" c="red">
                        Last try failed: {s.lastError}
                      </Text>
                    ) : null}
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap" justify="flex-end">
                      <Button
                        size="compact-xs"
                        variant="light"
                        leftSection={<IconSend size={12} />}
                        loading={busy === `r${s.id}`}
                        onClick={() =>
                          act(
                            `r${s.id}`,
                            () => insightsApi.runSchedule(s.id),
                            (r) => (r.sent ? 'Sent now.' : 'Could not send. See the note.'),
                          )
                        }
                      >
                        Send now
                      </Button>
                      {s.hasFile ? (
                        <Button
                          size="compact-xs"
                          variant="subtle"
                          leftSection={<IconDownload size={12} />}
                          onClick={() => insightsApi.scheduleFile(s.id, `${s.report}.csv`).catch((e) => toast.err(e))}
                        >
                          Latest
                        </Button>
                      ) : null}
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        color="red"
                        aria-label={`Delete schedule for ${s.report}`}
                        loading={busy === `d${s.id}`}
                        onClick={() => act(`d${s.id}`, () => insightsApi.deleteSchedule(s.id), 'Removed.')}
                      >
                        <IconTrash size={12} />
                      </Button>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Paper>
      ) : null}
      {edit && d ? (
        <ScheduleModal
          row={edit}
          d={d}
          onClose={() => setEdit(null)}
          onSaved={(r) => {
            q.setData(r);
            setEdit(null);
          }}
        />
      ) : null}
    </Stack>
  );
}

const DAYS = [
  ...Array.from({ length: 28 }, (_, i) => ({ value: String(i + 1), label: ordinal(i + 1) })),
  { value: '0', label: 'Last day of the month' },
];

function ordinal(n) {
  const s = n % 10 === 1 && n !== 11 ? 'st' : n % 10 === 2 && n !== 12 ? 'nd' : n % 10 === 3 && n !== 13 ? 'rd' : 'th';
  return `${n}${s}`;
}

// What each copy of a ready-made report covers, by how often it is sent (matches hajiri/reports/builtin.py).
const COVERS = { daily: 'yesterday', weekly: 'the last 7 days', monthly: 'the last 30 days' };

function ScheduleModal({ row, d, onClose, onSaved }) {
  const ready = d.readyMade ?? [];
  const first = row.builtin ? `ready:${row.builtin}` : row.reportId ? `saved:${row.reportId}` : ready[0] ? `ready:${ready[0].value}` : null;
  const [f, setF] = useState({
    report: first,
    frequency: row.frequency ?? 'daily',
    weekday: row.weekday != null ? String(row.weekday) : '0',
    dayOfMonth: row.dayOfMonth != null ? String(row.dayOfMonth) : '1',
    recipients: (row.recipients ?? []).map((r) => r.id),
    active: row.active ?? true,
  });
  const [busy, setBusy] = useState(false);
  const groups = [...new Set(ready.map((r) => r.group))].map((g) => ({
    group: `Ready-made: ${g}`,
    items: ready.filter((r) => r.group === g).map((r) => ({ value: `ready:${r.value}`, label: r.label })),
  }));
  if (d.reports.length)
    groups.push({ group: 'Reports you built', items: d.reports.map((r) => ({ value: `saved:${r.value}`, label: r.label })) });
  const isReady = f.report?.startsWith('ready:');
  const save = async () => {
    setBusy(true);
    try {
      const [kind, id] = [f.report.slice(0, 6), f.report.slice(6)];
      const body = {
        reportId: kind === 'saved:' ? id : null,
        builtin: kind === 'ready:' ? id : null,
        frequency: f.frequency,
        weekday: f.frequency === 'weekly' ? Number(f.weekday) : null,
        dayOfMonth: f.frequency === 'monthly' ? Number(f.dayOfMonth) : null,
        recipients: f.recipients,
        active: f.active,
      };
      onSaved(row.id ? await insightsApi.updateSchedule(row.id, body) : await insightsApi.createSchedule(body));
      toast.ok('Saved.');
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={row.id ? 'Change schedule' : 'Send a report regularly'} centered>
      <Stack>
        <Select
          label="Report"
          searchable
          data={groups}
          value={f.report}
          onChange={(v) => setF({ ...f, report: v })}
          allowDeselect={false}
          nothingFoundMessage="No report matches"
          description={
            <>
              Need something else? <Link to="/reports/builder">Build a report</Link>, save it, and it shows here.
            </>
          }
        />
        <Select
          label="How often"
          allowDeselect={false}
          value={f.frequency}
          onChange={(v) => setF({ ...f, frequency: v })}
          data={[
            { value: 'daily', label: 'Every day' },
            { value: 'weekly', label: 'Every week' },
            { value: 'monthly', label: 'Every month' },
          ]}
        />
        {f.frequency === 'weekly' ? (
          <Select
            label="On"
            description="Saturday sends it at the weekend."
            data={WEEKDAYS}
            value={f.weekday}
            onChange={(v) => setF({ ...f, weekday: v })}
            allowDeselect={false}
          />
        ) : null}
        {f.frequency === 'monthly' ? (
          <Select label="On" data={DAYS} value={f.dayOfMonth} onChange={(v) => setF({ ...f, dayOfMonth: v })} allowDeselect={false} />
        ) : null}
        {isReady ? (
          <Text size="xs" c="dimmed">
            Sent early in the morning. Reports over a period cover {COVERS[f.frequency]}; daily attendance covers yesterday; the monthly
            register covers the current Nepali month.
          </Text>
        ) : null}
        <MultiSelect label="Send to" searchable data={d.people} value={f.recipients} onChange={(v) => setF({ ...f, recipients: v })} />
        {row.id ? (
          <Switch label="On (turn off to pause)" checked={f.active} onChange={(e) => setF({ ...f, active: e.currentTarget.checked })} />
        ) : null}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!f.report || !f.recipients.length}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
