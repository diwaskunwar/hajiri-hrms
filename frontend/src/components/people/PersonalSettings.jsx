import { Alert, Badge, Button, Group, Modal, NumberInput, Paper, Select, Stack, Table, Text, Textarea, TextInput } from '@mantine/core';
import { IconPlus, IconRestore, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { del, get, post, put } from '../../api/client';
import { DateField } from '../BsDatePicker';
import { fmtAd } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** The person's employment status and the contract history behind it (probation, permanent, fixed-term and renewals). */
export function ContractSection({ employeeId, canEdit }) {
  const q = useQuery(() => get(`/employees/${employeeId}/contracts`), [employeeId]);
  const [edit, setEdit] = useState(null);
  const d = q.data;
  const remove = async (c) => {
    try {
      q.setData(await del(`/employees/${employeeId}/contracts/${c.id}`));
      toast.ok('Removed.');
    } catch (e) {
      toast.err(e);
    }
  };
  return (
    <Paper withBorder radius="md" p="md">
      <Group justify="space-between" mb="sm">
        <Group gap="xs">
          <Text fw={600}>Contract and status</Text>
          {d ? (
            <Badge variant="light" color={d.status.color}>
              {d.status.label}
              {d.status.date ? ` ${fmtAd(d.status.date)}` : ''}
            </Badge>
          ) : null}
        </Group>
        {canEdit ? (
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setEdit({})}>
            Add contract or renewal
          </Button>
        ) : null}
      </Group>
      {d?.contracts.length ? (
        <Table verticalSpacing={6} fz="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Type</Table.Th>
              <Table.Th>From</Table.Th>
              <Table.Th>Until</Table.Th>
              <Table.Th>Note</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {d.contracts.map((c) => (
              <Table.Tr key={c.id}>
                <Table.Td>{c.kindLabel}</Table.Td>
                <Table.Td>{fmtAd(c.startDate)}</Table.Td>
                <Table.Td>{c.endDate ? fmtAd(c.endDate) : 'No end date'}</Table.Td>
                <Table.Td>
                  <Text size="xs" c="dimmed">
                    {c.note}
                  </Text>
                </Table.Td>
                <Table.Td>
                  {canEdit ? (
                    <Group gap={4} justify="flex-end" wrap="nowrap">
                      <Button size="compact-xs" variant="subtle" onClick={() => setEdit(c)}>
                        Change
                      </Button>
                      <Button size="compact-xs" variant="subtle" color="red" aria-label="Remove contract" onClick={() => remove(c)}>
                        <IconTrash size={12} />
                      </Button>
                    </Group>
                  ) : null}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      ) : (
        <Text size="sm" c="dimmed">
          No contract recorded. Add the joining terms (for example six months of probation), then renewals as they happen.
        </Text>
      )}
      {edit && d ? (
        <ContractModal
          employeeId={employeeId}
          row={edit}
          kinds={d.kinds}
          onClose={() => setEdit(null)}
          onSaved={(r) => {
            q.setData(r);
            setEdit(null);
          }}
        />
      ) : null}
    </Paper>
  );
}

function ContractModal({ employeeId, row, kinds, onClose, onSaved }) {
  const [f, setF] = useState({ kind: row.kind ?? 'probation', startDate: row.startDate ?? null, endDate: row.endDate ?? null, note: row.note ?? '' });
  const [busy, setBusy] = useState(false);
  const needsEnd = f.kind === 'probation' || f.kind === 'fixed_term';
  const save = async () => {
    setBusy(true);
    try {
      const body = { kind: f.kind, startDate: f.startDate, endDate: f.endDate || null, note: f.note };
      onSaved(row.id ? await put(`/employees/${employeeId}/contracts/${row.id}`, body) : await post(`/employees/${employeeId}/contracts`, body));
      toast.ok('Saved.');
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={row.id ? 'Change contract' : 'Add contract or renewal'} centered>
      <Stack>
        <Select label="Type of employment" data={kinds} value={f.kind} onChange={(v) => setF({ ...f, kind: v })} allowDeselect={false} />
        <Group grow>
          <DateField label="From" value={f.startDate} onChange={(v) => setF({ ...f, startDate: v })} />
          <DateField label={needsEnd ? 'Until' : 'Until (optional)'} value={f.endDate} onChange={(v) => setF({ ...f, endDate: v })} />
        </Group>
        {f.kind === 'probation' ? (
          <Text size="xs" c="dimmed">
            Probation can be at most six months. When it ends, add the next record (for example Permanent).
          </Text>
        ) : null}
        <Textarea label="Note" placeholder="Renewal terms, salary letter number…" value={f.note} onChange={(e) => setF({ ...f, note: e.currentTarget.value })} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!f.startDate || (needsEnd && !f.endDate)}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** This person's attendance rules: each starts as their shift's (the company default) and can be changed for them alone. */
export function AttendanceRuleSection({ employeeId, canEdit }) {
  const q = useQuery(() => get(`/employees/${employeeId}/attendance-rule`), [employeeId]);
  const [vals, setVals] = useState(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const d = q.data;
  const cur = vals ?? Object.fromEntries((d?.rules ?? []).map((r) => [r.key, r.own]));
  const save = async (body) => {
    setBusy(true);
    try {
      const r = await put(`/employees/${employeeId}/attendance-rule`, body);
      q.setData(r);
      setVals(null);
      toast.ok(`Saved. ${r.recalculatedDays} recent days were worked out again.`);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  if (!d) return null;
  const changed = d.rules.some((r) => r.own !== null && r.own !== undefined);
  return (
    <Paper withBorder radius="md" p="md">
      <Group justify="space-between" mb={4}>
        <Text fw={600}>Attendance rules for this person</Text>
        {changed ? (
          <Badge variant="light" color="blue">
            Own rules
          </Badge>
        ) : (
          <Badge variant="light" color="gray">
            Same as the company
          </Badge>
        )}
      </Group>
      <Text size="sm" c="dimmed" mb="sm">
        {d.shift ? `Everyone on the ${d.shift.name} shift uses the company values. ` : 'No shift assigned today. '}
        Leave a box empty to use the company value; fill it to give this person their own.
      </Text>
      {!d.shift ? (
        <Alert variant="light" color="yellow" mb="sm">
          Give this person a shift first; their own rules apply on top of it.
        </Alert>
      ) : null}
      <Table verticalSpacing={6} fz="sm">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Rule</Table.Th>
            <Table.Th ta="right">Company</Table.Th>
            <Table.Th w={170}>This person</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {d.rules.map((r) => (
            <Table.Tr key={r.key}>
              <Table.Td>{r.label}</Table.Td>
              <Table.Td ta="right">{r.company ?? '—'} min</Table.Td>
              <Table.Td>
                <NumberInput
                  size="xs"
                  aria-label={`${r.label} for this person`}
                  placeholder={r.company != null ? `${r.company} (company)` : 'company'}
                  value={cur[r.key] ?? ''}
                  onChange={(v) => setVals({ ...cur, [r.key]: v === '' ? null : Number(v) })}
                  min={0}
                  max={720}
                  suffix=" min"
                  disabled={!canEdit}
                />
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      {canEdit ? (
        <Stack gap="xs" mt="sm">
          <TextInput size="xs" placeholder="Why this person is different (optional)" value={note || d.note || ''} onChange={(e) => setNote(e.currentTarget.value)} />
          <Group justify="space-between">
            <Button
              size="xs"
              variant="subtle"
              color="gray"
              leftSection={<IconRestore size={14} />}
              disabled={!changed}
              loading={busy}
              onClick={() => save({})}
            >
              Use company rules again
            </Button>
            <Button size="xs" loading={busy} disabled={!vals && !note} onClick={() => save({ ...cur, note: note || d.note })}>
              Save
            </Button>
          </Group>
        </Stack>
      ) : null}
    </Paper>
  );
}
