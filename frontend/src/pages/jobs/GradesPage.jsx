import { Alert, Badge, Button, Group, Modal, NumberInput, Paper, ScrollArea, Stack, Switch, Table, Text, TextInput } from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { jobs, money } from '../../api/jobs';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { SectionTitle } from '../../components/PageHeader';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** Grades with their monthly basic pay band, and job families. */
export default function GradesPage() {
  const q = useQuery(() => jobs.catalogue(), []);
  const [grade, setGrade] = useState(null);
  const [family, setFamily] = useState(null);
  const [removing, setRemoving] = useState(null);
  const grades = q.data?.grades ?? [];
  const families = q.data?.families ?? [];

  return (
    <Stack gap="lg">
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      <div>
        <SectionTitle
          hint="Each grade's band is a monthly basic salary range. Compa-ratio (basic ÷ midpoint) shows where each person sits; merit cycles use it."
          actions={
            <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setGrade({})}>
              Add grade
            </Button>
          }
        >
          Grades and pay bands
        </SectionTitle>
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table highlightOnHover verticalSpacing="xs" miw={640}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Grade</Table.Th>
                  <Table.Th>Name</Table.Th>
                  <Table.Th ta="right">Minimum</Table.Th>
                  <Table.Th ta="right">Midpoint</Table.Th>
                  <Table.Th ta="right">Maximum</Table.Th>
                  <Table.Th ta="right">Designations</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {grades.map((g) => (
                  <Table.Tr key={g.id} style={{ cursor: 'pointer', opacity: g.active ? 1 : 0.55 }} onClick={() => setGrade(g)}>
                    <Table.Td>
                      <Group gap={6}>
                        <Text size="sm" ff="monospace">
                          {g.code}
                        </Text>
                        {g.rank ? (
                          <Badge size="xs" variant="light">
                            rank {g.rank}
                          </Badge>
                        ) : null}
                      </Group>
                    </Table.Td>
                    <Table.Td>{g.nameEn}</Table.Td>
                    {g.payMin ? (
                      <>
                        <Table.Td ta="right">{money(g.payMin)}</Table.Td>
                        <Table.Td ta="right">{money(g.payMid)}</Table.Td>
                        <Table.Td ta="right">{money(g.payMax)}</Table.Td>
                      </>
                    ) : (
                      <Table.Td colSpan={3} ta="right">
                        <Text size="xs" c="dimmed">
                          No band set
                        </Text>
                      </Table.Td>
                    )}
                    <Table.Td ta="right">{g.designations}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
        {!q.loading && !grades.length ? (
          <Text size="sm" c="dimmed" mt="xs">
            No grades yet. Add your grade structure (for example G1 to G10), then place each designation in a grade.
          </Text>
        ) : null}
      </div>

      <div>
        <SectionTitle
          hint="Groups of related jobs (Production, Engineering, Sales, Finance). KPI libraries and reports group by family."
          actions={
            <Button size="xs" variant="default" leftSection={<IconPlus size={14} />} onClick={() => setFamily({})}>
              Add family
            </Button>
          }
        >
          Job families
        </SectionTitle>
        <Group gap="xs">
          {families.map((f) => (
            <Button key={f.id} variant="light" size="xs" onClick={() => setFamily(f)} color={f.active ? 'blue' : 'gray'}>
              {f.nameEn} · {f.designations}
            </Button>
          ))}
          {!q.loading && !families.length ? (
            <Text size="sm" c="dimmed">
              No job families yet.
            </Text>
          ) : null}
        </Group>
      </div>

      {grade ? (
        <GradeModal
          row={grade}
          onClose={() => setGrade(null)}
          onRemove={grade.id ? () => setRemoving({ kind: 'grade', row: grade }) : null}
          onSaved={async () => {
            setGrade(null);
            await q.reload();
          }}
        />
      ) : null}
      {family ? (
        <FamilyModal
          row={family}
          onClose={() => setFamily(null)}
          onRemove={family.id ? () => setRemoving({ kind: 'family', row: family }) : null}
          onSaved={async () => {
            setFamily(null);
            await q.reload();
          }}
        />
      ) : null}
      <ConfirmDialog
        opened={!!removing}
        title={`Delete ${removing?.row.nameEn ?? ''}?`}
        message={
          removing?.kind === 'grade'
            ? 'Only a grade no designation uses can be deleted; otherwise mark it inactive.'
            : 'Designations in this family keep their grade and lose the family.'
        }
        confirmLabel="Delete"
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          try {
            if (removing.kind === 'grade') await jobs.deleteGrade(removing.row.id);
            else await jobs.deleteFamily(removing.row.id);
            toast.ok('Deleted.');
            setGrade(null);
            setFamily(null);
            await q.reload();
          } catch (e) {
            toast.err(e);
          }
          setRemoving(null);
        }}
      />
    </Stack>
  );
}

const num = (v) => (v === '' || v == null ? null : Number(v).toFixed(2));

function GradeModal({ row, onClose, onSaved, onRemove }) {
  const [f, setF] = useState({
    code: row.code ?? '',
    nameEn: row.nameEn ?? '',
    rank: row.rank ?? '',
    payMin: row.payMin ?? '',
    payMid: row.payMid ?? '',
    payMax: row.payMax ?? '',
    note: row.note ?? '',
    active: row.active ?? true,
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((x) => ({ ...x, [k]: v }));
  const save = async () => {
    setBusy(true);
    try {
      const body = {
        code: f.code.trim(),
        nameEn: f.nameEn.trim(),
        rank: f.rank === '' ? null : Number(f.rank),
        payMin: num(f.payMin),
        payMid: num(f.payMid),
        payMax: num(f.payMax),
        note: f.note || null,
        active: f.active,
      };
      if (row.id) await jobs.updateGrade(row.id, body);
      else await jobs.createGrade(body);
      toast.ok('Saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  const rs = { min: 0, decimalScale: 2, thousandSeparator: ',', prefix: 'Rs ' };
  return (
    <Modal opened onClose={onClose} title={row.id ? `Edit grade ${row.code}` : 'Add grade'} centered>
      <Stack>
        <Group grow>
          <TextInput label="Code" required value={f.code} onChange={(e) => set('code')(e.currentTarget.value)} maxLength={40} />
          <NumberInput label="Rank" description="1 = most junior" value={f.rank} onChange={set('rank')} min={1} max={99} />
        </Group>
        <TextInput label="Name" required value={f.nameEn} onChange={(e) => set('nameEn')(e.currentTarget.value)} maxLength={120} />
        <Text size="sm" fw={500}>
          Monthly basic pay band
        </Text>
        <Group grow>
          <NumberInput label="Minimum" value={f.payMin} onChange={set('payMin')} {...rs} />
          <NumberInput label="Midpoint" description="Blank: halfway" value={f.payMid} onChange={set('payMid')} {...rs} />
          <NumberInput label="Maximum" value={f.payMax} onChange={set('payMax')} {...rs} />
        </Group>
        <TextInput label="Note" value={f.note} onChange={(e) => set('note')(e.currentTarget.value)} maxLength={500} />
        {row.id ? <Switch label="Active" checked={f.active} onChange={(e) => set('active')(e.currentTarget.checked)} /> : null}
        <Group justify="space-between">
          {onRemove ? (
            <Button variant="subtle" color="red" onClick={onRemove}>
              Delete
            </Button>
          ) : (
            <span />
          )}
          <Group>
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={save} loading={busy} disabled={!f.code.trim() || !f.nameEn.trim()}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}

function FamilyModal({ row, onClose, onSaved, onRemove }) {
  const [f, setF] = useState({ code: row.code ?? '', nameEn: row.nameEn ?? '', description: row.description ?? '', active: row.active ?? true });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const body = { code: f.code.trim(), nameEn: f.nameEn.trim(), description: f.description || null, active: f.active };
      if (row.id) await jobs.updateFamily(row.id, body);
      else await jobs.createFamily(body);
      toast.ok('Saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={row.id ? `Edit ${row.nameEn}` : 'Add job family'} centered>
      <Stack>
        <TextInput label="Code" required value={f.code} onChange={(e) => setF({ ...f, code: e.currentTarget.value })} maxLength={20} />
        <TextInput label="Name" required value={f.nameEn} onChange={(e) => setF({ ...f, nameEn: e.currentTarget.value })} maxLength={120} />
        <TextInput
          label="Description"
          value={f.description}
          onChange={(e) => setF({ ...f, description: e.currentTarget.value })}
          maxLength={500}
        />
        {row.id ? <Switch label="Active" checked={f.active} onChange={(e) => setF({ ...f, active: e.currentTarget.checked })} /> : null}
        <Group justify="space-between">
          {onRemove ? (
            <Button variant="subtle" color="red" onClick={onRemove}>
              Delete
            </Button>
          ) : (
            <span />
          )}
          <Group>
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={save} loading={busy} disabled={!f.code.trim() || !f.nameEn.trim()}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}
