import { Alert, Badge, Button, Group, Modal, Paper, ScrollArea, Select, Stack, Switch, Table, Text, TextInput } from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { contractorsApi as api } from '../../api/contractors';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { SectionTitle } from '../../components/PageHeader';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** Cost centres (a plant, a line, a service department). Org units carry a default one; payroll journals split by it. */
export default function CostCentresPage() {
  const q = useQuery(() => api.costCentres(), []);
  const [editing, setEditing] = useState(null);
  const [removing, setRemoving] = useState(null);
  const rows = q.data?.costCentres ?? [];
  const name = (id) => rows.find((r) => r.id === id)?.name_en;
  return (
    <Stack gap="md">
      <SectionTitle
        hint="Give each org unit (Employees, Org structure) its cost centre, or set one on a person's assignment. Payroll journals split salary cost by it, and Tally receives it as a cost centre allocation."
        actions={
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setEditing({})}>
            Add cost centre
          </Button>
        }
      >
        Cost centres
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      <Paper withBorder radius="md">
        <ScrollArea>
          <Table highlightOnHover verticalSpacing="xs" miw={560}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Code</Table.Th>
                <Table.Th>Name (as in Tally)</Table.Th>
                <Table.Th>Under</Table.Th>
                <Table.Th ta="right">Units</Table.Th>
                <Table.Th ta="right">People</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((r) => (
                <Table.Tr key={r.id} style={{ cursor: 'pointer', opacity: r.active ? 1 : 0.55 }} onClick={() => setEditing(r)}>
                  <Table.Td ff="monospace">{r.code}</Table.Td>
                  <Table.Td>{r.name_en}</Table.Td>
                  <Table.Td>{r.parent_id ? name(r.parent_id) : ''}</Table.Td>
                  <Table.Td ta="right">{r.units}</Table.Td>
                  <Table.Td ta="right">{r.people}</Table.Td>
                  <Table.Td>
                    {!r.active ? (
                      <Badge size="xs" color="gray" variant="light">
                        inactive
                      </Badge>
                    ) : null}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
      {!q.loading && !rows.length ? (
        <Text size="sm" c="dimmed">
          No cost centres yet. Without them, salary cost posts to the accounts without a cost centre.
        </Text>
      ) : null}
      {editing ? (
        <EditModal
          row={editing}
          rows={rows}
          onClose={() => setEditing(null)}
          onRemove={editing.id ? () => setRemoving(editing) : null}
          onSaved={async () => {
            setEditing(null);
            await q.reload();
          }}
        />
      ) : null}
      <ConfirmDialog
        opened={!!removing}
        title={`Delete ${removing?.name_en ?? ''}?`}
        message="Only a cost centre nothing uses can be deleted; otherwise mark it inactive."
        confirmLabel="Delete"
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          try {
            await api.deleteCostCentre(removing.id);
            toast.ok('Deleted.');
            setEditing(null);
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

function EditModal({ row, rows, onClose, onSaved, onRemove }) {
  const [f, setF] = useState({
    code: row.code ?? '',
    nameEn: row.name_en ?? '',
    parentId: row.parent_id ?? null,
    active: row.active ?? true,
    note: row.note ?? '',
  });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const body = { code: f.code.trim(), nameEn: f.nameEn.trim(), parentId: f.parentId, active: f.active, note: f.note || null };
      if (row.id) await api.updateCostCentre(row.id, body);
      else await api.createCostCentre(body);
      toast.ok('Saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={row.id ? `Edit ${row.name_en}` : 'Add cost centre'} centered>
      <Stack>
        <TextInput label="Code" required value={f.code} onChange={(e) => setF({ ...f, code: e.currentTarget.value })} maxLength={20} />
        <TextInput
          label="Name"
          description="As the cost centre is named in Tally"
          required
          value={f.nameEn}
          onChange={(e) => setF({ ...f, nameEn: e.currentTarget.value })}
          maxLength={120}
        />
        <Select
          label="Under"
          clearable
          data={rows.filter((r) => r.id !== row.id).map((r) => ({ value: r.id, label: `${r.code} ${r.name_en}` }))}
          value={f.parentId}
          onChange={(v) => setF({ ...f, parentId: v })}
        />
        <TextInput label="Note" value={f.note} onChange={(e) => setF({ ...f, note: e.currentTarget.value })} maxLength={500} />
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
