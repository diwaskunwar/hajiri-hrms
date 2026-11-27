import { Alert, Badge, Button, Group, Modal, NumberInput, Paper, ScrollArea, Select, Stack, Table, Text, TextInput } from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CYCLE_STATUS, jobs } from '../../api/jobs';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { fmtDate, todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** Increment rounds: from performance ratings and the merit matrix to approved salary revisions. */
export default function MeritCyclesPage() {
  const q = useQuery(() => jobs.cycles(), []);
  const nav = useNavigate();
  const [creating, setCreating] = useState(false);
  const rows = q.data?.cycles ?? [];
  return (
    <Stack gap="md">
      <SectionTitle
        hint="Build proposals from a review cycle's ratings and each person's place in their pay band, adjust them, then a second HR or payroll user approves. Applying writes the new salaries; an arrears run pays any months already locked."
        actions={
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setCreating(true)}>
            New merit cycle
          </Button>
        }
      >
        Merit and increments
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {!q.loading && !rows.length ? (
        <EmptyState title="No merit cycles yet" hint="Start one when performance reviews are released." />
      ) : (
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table highlightOnHover verticalSpacing="xs" miw={600}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Cycle</Table.Th>
                  <Table.Th>Effective from</Table.Th>
                  <Table.Th ta="right">Budget</Table.Th>
                  <Table.Th>Status</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((c) => (
                  <Table.Tr key={c.id} style={{ cursor: 'pointer' }} onClick={() => nav(`/jobs/merit/${c.id}`)}>
                    <Table.Td>{c.name}</Table.Td>
                    <Table.Td>{fmtDate(c.effectiveFrom)}</Table.Td>
                    <Table.Td ta="right">{Number(c.budgetPct)}%</Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={CYCLE_STATUS[c.status].color}>
                        {CYCLE_STATUS[c.status].label}
                      </Badge>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      )}
      {creating ? (
        <CreateModal
          perfCycles={q.data?.perfCycles ?? []}
          onClose={() => setCreating(false)}
          onCreated={(id) => nav(`/jobs/merit/${id}`)}
        />
      ) : null}
    </Stack>
  );
}

function CreateModal({ perfCycles, onClose, onCreated }) {
  const [f, setF] = useState({ name: '', perfCycleId: perfCycles[0]?.id ?? null, effectiveFrom: todayNpt(), budgetPct: 5 });
  const [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true);
    try {
      const r = await jobs.createCycle({
        name: f.name.trim(),
        perfCycleId: f.perfCycleId,
        effectiveFrom: f.effectiveFrom,
        budgetPct: Number(f.budgetPct || 0).toFixed(2),
      });
      toast.ok('Merit cycle created. Build the proposals next.');
      onCreated(r.cycle.id);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title="New merit cycle" centered>
      <Stack>
        <TextInput
          label="Name"
          placeholder="Increments 2083/84"
          required
          value={f.name}
          onChange={(e) => setF({ ...f, name: e.currentTarget.value })}
          maxLength={120}
        />
        <Select
          label="Ratings from review cycle"
          description="Without one, everyone gets the matrix's no-rating increase"
          clearable
          data={perfCycles.map((p) => ({ value: p.id, label: p.name }))}
          value={f.perfCycleId}
          onChange={(v) => setF({ ...f, perfCycleId: v })}
        />
        <Group grow>
          <TextInput
            label="Effective from"
            type="date"
            value={f.effectiveFrom}
            onChange={(e) => setF({ ...f, effectiveFrom: e.currentTarget.value })}
          />
          <NumberInput
            label="Budget"
            description="% of monthly basic"
            value={f.budgetPct}
            onChange={(v) => setF({ ...f, budgetPct: v })}
            min={0}
            max={100}
            decimalScale={2}
            suffix="%"
          />
        </Group>
        <Text size="xs" c="dimmed">
          The merit matrix starts from an example. Set your own increases on the next screen before building proposals.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={create} loading={busy} disabled={!f.name.trim() || !f.effectiveFrom}>
            Create
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
