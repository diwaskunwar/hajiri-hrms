import {
  ActionIcon,
  Badge,
  Button,
  Group,
  Modal,
  Paper,
  ScrollArea,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  TagsInput,
  Text,
  Textarea,
  TextInput,
  UnstyledButton,
} from '@mantine/core';
import { IconChevronLeft, IconChevronRight, IconRepeat, IconTrash } from '@tabler/icons-react';
import { useMemo, useState } from 'react';
import { PRIORITY_COLOR, PRIORITY_LABEL, REPEAT_LABEL, tasks as tasksApi } from '../../api/tasks';
import { DateField } from '../../components/BsDatePicker';
import { fmtDateShort, safeAdToBs, todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const RANK = { urgent: 0, high: 1, normal: 2, low: 3 };

/** The board as a sortable list: easier than columns when there are many tasks. */
export function TaskListView({ board, tasks, onOpen }) {
  const [sort, setSort] = useState('due');
  const [show, setShow] = useState('open');
  const [who, setWho] = useState(null);
  const col = (id) => board.columns.find((c) => c.id === id)?.name ?? id;
  const people = useMemo(() => {
    const m = new Map();
    for (const t of tasks) for (const a of t.assignees) m.set(a.userId, a.name);
    return [...m].map(([value, label]) => ({ value, label }));
  }, [tasks]);
  const rows = tasks
    .filter((t) => (show === 'open' ? !t.completed_at : show === 'done' ? !!t.completed_at : true))
    .filter((t) => !who || t.assignees.some((a) => a.userId === who))
    .sort((a, b) =>
      sort === 'priority'
        ? RANK[a.priority] - RANK[b.priority]
        : sort === 'title'
          ? a.title.localeCompare(b.title)
          : (a.due_date ?? '9999').localeCompare(b.due_date ?? '9999'),
    );
  const today = todayNpt();
  return (
    <Stack gap="sm">
      <Group gap="xs">
        <Select
          size="xs"
          w={150}
          aria-label="Show"
          allowDeselect={false}
          value={show}
          onChange={setShow}
          data={[
            { value: 'open', label: 'Not done yet' },
            { value: 'done', label: 'Done' },
            { value: 'all', label: 'Everything' },
          ]}
        />
        <Select
          size="xs"
          w={160}
          aria-label="Sort by"
          allowDeselect={false}
          value={sort}
          onChange={setSort}
          data={[
            { value: 'due', label: 'Sort by due date' },
            { value: 'priority', label: 'Sort by priority' },
            { value: 'title', label: 'Sort by name' },
          ]}
        />
        {people.length ? (
          <Select size="xs" w={180} placeholder="Anyone" clearable aria-label="Assigned to" value={who} onChange={setWho} data={people} />
        ) : null}
      </Group>
      <Paper withBorder radius="md">
        <ScrollArea>
          <Table highlightOnHover verticalSpacing="xs" miw={640}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Task</Table.Th>
                <Table.Th>Stage</Table.Th>
                <Table.Th>Priority</Table.Th>
                <Table.Th>Due</Table.Th>
                <Table.Th>Who</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((t) => (
                <Table.Tr key={t.id} style={{ cursor: 'pointer' }} onClick={() => onOpen(t.id)}>
                  <Table.Td>
                    <Group gap={6} wrap="nowrap">
                      {t.recurrence ? <IconRepeat size={13} /> : null}
                      <Text size="sm" {...(t.completed_at ? { td: 'line-through', c: 'dimmed' } : {})}>
                        {t.title}
                      </Text>
                      {t.subtasks_total ? (
                        <Text size="xs" c="dimmed">
                          {t.subtasks_done}/{t.subtasks_total} steps
                        </Text>
                      ) : null}
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{col(t.column_id)}</Text>
                  </Table.Td>
                  <Table.Td>
                    <Badge size="xs" variant="light" color={PRIORITY_COLOR[t.priority]}>
                      {PRIORITY_LABEL[t.priority]}
                    </Badge>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm" c={!t.completed_at && t.due_date && t.due_date < today ? 'red' : undefined}>
                      {t.due_date ? fmtDateShort(t.due_date) : '—'}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{t.assignees.map((a) => a.name).join(', ') || '—'}</Text>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
      {!rows.length ? (
        <Text size="sm" c="dimmed" ta="center">
          Nothing to show.
        </Text>
      ) : null}
    </Stack>
  );
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const iso = (d) => d.toISOString().slice(0, 10);

/** A month of due dates: this board's tasks, or everything on all your boards. */
export function TaskCalendarView({ boardId, onOpen }) {
  const [month, setMonth] = useState(() => todayNpt().slice(0, 7));
  const [all, setAll] = useState(false);
  const first = new Date(`${month}-01T00:00:00Z`);
  const start = new Date(first);
  start.setUTCDate(1 - first.getUTCDay());
  const days = Array.from({ length: 42 }, (_, i) => {
    const d = new Date(start);
    d.setUTCDate(start.getUTCDate() + i);
    return iso(d);
  });
  const q = useQuery(() => tasksApi.calendar(days[0], days[41]), [days[0]]);
  const items = (q.data?.tasks ?? []).filter((t) => all || t.board_id === boardId);
  const byDay = new Map();
  for (const t of items) {
    const k = t.due_date ?? t.start_date;
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(t);
  }
  const shift = (n) => {
    const d = new Date(first);
    d.setUTCMonth(d.getUTCMonth() + n);
    setMonth(iso(d).slice(0, 7));
  };
  const today = todayNpt();
  const label = first.toLocaleString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' });
  return (
    <Stack gap="sm">
      <Group justify="space-between">
        <Group gap="xs">
          <ActionIcon variant="default" aria-label="Previous month" onClick={() => shift(-1)}>
            <IconChevronLeft size={16} />
          </ActionIcon>
          <Text fw={600} w={150} ta="center">
            {label}
          </Text>
          <ActionIcon variant="default" aria-label="Next month" onClick={() => shift(1)}>
            <IconChevronRight size={16} />
          </ActionIcon>
          <Button size="xs" variant="subtle" onClick={() => setMonth(todayNpt().slice(0, 7))}>
            Today
          </Button>
        </Group>
        <Switch label="All my boards" checked={all} onChange={(e) => setAll(e.currentTarget.checked)} />
      </Group>
      <SimpleGrid cols={7} spacing={4}>
        {WEEKDAYS.map((w) => (
          <Text key={w} size="xs" c="dimmed" ta="center" fw={600}>
            {w}
          </Text>
        ))}
        {days.map((d) => {
          const bs = safeAdToBs(d);
          const list = byDay.get(d) ?? [];
          const inMonth = d.startsWith(month);
          return (
            <Paper
              key={d}
              withBorder
              radius="sm"
              p={4}
              mih={92}
              style={{
                opacity: inMonth ? 1 : 0.45,
                borderColor: d === today ? 'var(--mantine-color-brand-5)' : undefined,
              }}
            >
              <Group justify="space-between" gap={2}>
                <Text size="xs" fw={d === today ? 700 : 500}>
                  {Number(d.slice(8))}
                </Text>
                {bs ? (
                  <Text size="10px" c="dimmed">
                    {bs.day}
                  </Text>
                ) : null}
              </Group>
              <Stack gap={2} mt={2}>
                {list.slice(0, 3).map((t) => (
                  <UnstyledButton key={t.id} onClick={() => onOpen(t.id)} title={`${t.title} · ${t.board_name}`}>
                    <Text
                      size="10px"
                      truncate
                      px={4}
                      style={{ borderRadius: 3, background: `var(--mantine-color-${PRIORITY_COLOR[t.priority]}-light)` }}
                      {...(t.completed_at ? { td: 'line-through' } : {})}
                    >
                      {t.title}
                    </Text>
                  </UnstyledButton>
                ))}
                {list.length > 3 ? (
                  <Text size="10px" c="dimmed">
                    +{list.length - 3} more
                  </Text>
                ) : null}
              </Stack>
            </Paper>
          );
        })}
      </SimpleGrid>
      <Text size="xs" c="dimmed">
        Big numbers are English dates; the small grey number is the Nepali date.
      </Text>
    </Stack>
  );
}

/** Ready-made tasks: pick one to add it with its checklist and steps, or save a new one. */
export function TemplatesModal({ board, canManage, onClose, onCreated }) {
  const q = useQuery(() => tasksApi.templates(board.id), [board.id]);
  const [picked, setPicked] = useState(null);
  const [due, setDue] = useState(null);
  const [making, setMaking] = useState(false);
  const [busy, setBusy] = useState(false);
  const list = q.data?.templates ?? [];
  const add = async () => {
    setBusy(true);
    try {
      await tasksApi.fromTemplate(board.id, picked.id, { dueDate: due });
      toast.ok('Task added.');
      onCreated();
      onClose();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title="Ready-made tasks" size="lg" centered>
      {making ? (
        <NewTemplate board={board} onCancel={() => setMaking(false)} onSaved={async () => { setMaking(false); await q.reload(); }} />
      ) : (
        <Stack>
          <Text size="sm" c="dimmed">
            Save tasks you do again and again (a monthly machine check, a new-joiner setup) and add them in one click.
          </Text>
          {list.map((t) => (
            <Paper
              key={t.id}
              withBorder
              radius="md"
              p="sm"
              style={{ cursor: 'pointer', borderColor: picked?.id === t.id ? 'var(--mantine-color-brand-5)' : undefined }}
              onClick={() => setPicked(t)}
            >
              <Group justify="space-between">
                <div>
                  <Text size="sm" fw={600}>
                    {t.name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {t.checklist.length ? `${t.checklist.length} checklist items` : 'No checklist'}
                    {t.subtasks.length ? ` · ${t.subtasks.length} steps` : ''}
                    {t.recurrence ? ` · ${REPEAT_LABEL[t.recurrence.freq].toLowerCase()}` : ''}
                    {t.boardId ? '' : ' · for everyone'}
                  </Text>
                </div>
                {canManage ? (
                  <ActionIcon
                    variant="subtle"
                    color="red"
                    aria-label={`Delete ${t.name}`}
                    onClick={async (e) => {
                      e.stopPropagation();
                      try {
                        await tasksApi.removeTemplate(t.id);
                        await q.reload();
                      } catch (err) {
                        toast.err(err);
                      }
                    }}
                  >
                    <IconTrash size={14} />
                  </ActionIcon>
                ) : null}
              </Group>
            </Paper>
          ))}
          {!q.loading && !list.length ? (
            <Text size="sm" c="dimmed">
              No ready-made tasks yet.
            </Text>
          ) : null}
          {picked ? (
            <DateField label={picked.recurrence ? 'First due date' : 'Due date (optional)'} value={due} onChange={setDue} />
          ) : null}
          <Group justify="space-between">
            {canManage ? (
              <Button variant="default" onClick={() => setMaking(true)}>
                Save a new one
              </Button>
            ) : (
              <span />
            )}
            <Button onClick={add} loading={busy} disabled={!picked || (picked.recurrence && !due)}>
              Add task
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

function NewTemplate({ board, onCancel, onSaved }) {
  const [f, setF] = useState({ name: '', title: '', description: '', priority: 'normal', checklist: [], subtasks: [], repeat: null });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await tasksApi.createTemplate(board.id, {
        name: f.name.trim(),
        title: f.title.trim() || f.name.trim(),
        description: f.description || null,
        priority: f.priority,
        checklist: f.checklist,
        subtasks: f.subtasks,
        recurrence: f.repeat ? { freq: f.repeat, interval: 1 } : null,
      });
      toast.ok('Saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Stack>
      <TextInput label="Name" placeholder="Monthly machine check" value={f.name} onChange={(e) => setF({ ...f, name: e.currentTarget.value })} maxLength={80} />
      <TextInput label="Task title" description="Leave empty to use the name" value={f.title} onChange={(e) => setF({ ...f, title: e.currentTarget.value })} maxLength={200} />
      <Textarea label="Description" autosize minRows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.currentTarget.value })} />
      <Group grow>
        <Select
          label="Priority"
          allowDeselect={false}
          value={f.priority}
          onChange={(v) => setF({ ...f, priority: v })}
          data={Object.entries(PRIORITY_LABEL).map(([value, label]) => ({ value, label }))}
        />
        <Select
          label="Repeat"
          placeholder="Does not repeat"
          clearable
          value={f.repeat}
          onChange={(v) => setF({ ...f, repeat: v })}
          data={Object.entries(REPEAT_LABEL).map(([value, label]) => ({ value, label }))}
        />
      </Group>
      <TagsInput label="Checklist" placeholder="Type an item and press Enter" value={f.checklist} onChange={(v) => setF({ ...f, checklist: v })} />
      <TagsInput label="Smaller steps" placeholder="Type a step and press Enter" value={f.subtasks} onChange={(v) => setF({ ...f, subtasks: v })} />
      <Group justify="flex-end">
        <Button variant="default" onClick={onCancel}>
          Back
        </Button>
        <Button onClick={save} loading={busy} disabled={!f.name.trim()}>
          Save
        </Button>
      </Group>
    </Stack>
  );
}
