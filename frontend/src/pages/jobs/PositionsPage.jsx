import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  ScrollArea,
  SegmentedControl,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { IconArmchair, IconPlus, IconSearch, IconUsersPlus } from '@tabler/icons-react';
import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { contractorsApi } from '../../api/contractors';
import { jobs, money, POSITION_STATUS } from '../../api/jobs';
import { people } from '../../api/people';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { EmployeePicker } from '../../components/EmployeePicker';
import { EmptyState } from '../../components/EmptyState';
import { StatStrip } from '../../components/Kpi';
import { SectionTitle } from '../../components/PageHeader';
import { PageToolbar } from '../../components/PageToolbar';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const ICON = { size: 14, stroke: 1.6 };

/**
 * Positions: the seats of the organisation, filled or not. Vacant ones can be hired for (a hiring request names the
 * position); frozen ones wait; closed ones are no longer needed. One person holds at most one position.
 */
export default function PositionsPage() {
  const q = useQuery(() => jobs.positions(), []);
  const lookups = useQuery(() => Promise.all([people.structure(), contractorsApi.costCentres().catch(() => ({ costCentres: [] }))]), []);
  const [show, setShow] = useState('all');
  const [search, setSearch] = useState('');
  const [edit, setEdit] = useState(null);
  const [fill, setFill] = useState(null);
  const [seed, setSeed] = useState(false);
  const [busy, setBusy] = useState(false);
  const d = q.data;
  const rows = useMemo(() => {
    const s = search.trim().toLowerCase();
    return (d?.positions ?? []).filter((p) => {
      if (show === 'vacant' && !p.vacant) return false;
      if (show === 'filled' && (p.vacant || !p.holder)) return false;
      if (show === 'frozen' && p.status !== 'frozen') return false;
      if (show === 'closed' && p.status !== 'closed') return false;
      if (show === 'all' && p.status === 'closed') return false;
      if (!s) return true;
      return [p.code, p.title, p.department, p.branch, p.holder?.name, p.designation].some((v) => (v ?? '').toLowerCase().includes(s));
    });
  }, [d, show, search]);

  const [structure, cc] = lookups.data ?? [{}, {}];
  const opts = {
    units: (structure.units ?? []).map((u) => ({ value: u.id, label: u.name_en })),
    branches: (structure.branches ?? []).map((b) => ({ value: b.id, label: b.name_en })),
    designations: (structure.designations ?? []).filter((x) => x.active !== false).map((x) => ({ value: x.id, label: x.name_en })),
    costCentres: (cc.costCentres ?? []).filter((x) => x.active !== false).map((x) => ({ value: x.id, label: `${x.code} ${x.name_en}` })),
    positions: (d?.positions ?? []).filter((p) => p.status !== 'closed').map((p) => ({ value: p.id, label: `${p.code} ${p.title}` })),
  };

  const makeFromStaff = async () => {
    setBusy(true);
    try {
      const r = await jobs.positionsFromStaff();
      q.setData(r);
      toast.ok(`${r.made} positions made${r.linked ? `, ${r.linked} reporting lines linked` : ''}.`, 'Positions');
      setSeed(false);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack gap="md">
      <SectionTitle hint="Every seat in the company, filled or not. Hire for vacant ones, freeze the ones on hold, close the ones no longer needed.">
        Positions
      </SectionTitle>
      <PageToolbar>
        <TextInput
          placeholder="Find a position or person"
          leftSection={<IconSearch size={16} stroke={1.6} />}
          value={search}
          onChange={(e) => setSearch(e.currentTarget.value)}
          w={{ base: '100%', sm: 260 }}
          aria-label="Find a position"
        />
        <SegmentedControl
          value={show}
          onChange={setShow}
          data={[
            { value: 'all', label: 'All' },
            { value: 'vacant', label: `Vacant${d ? ` (${d.summary.vacant})` : ''}` },
            { value: 'filled', label: 'Filled' },
            { value: 'frozen', label: 'Frozen' },
            { value: 'closed', label: 'Closed' },
          ]}
        />
      </PageToolbar>
      <PageToolbar end gap="xs">
        {d?.withoutPosition ? (
          <Button variant="default" leftSection={<IconUsersPlus {...ICON} />} onClick={() => setSeed(true)}>
            Make positions for {d.withoutPosition} {d.withoutPosition === 1 ? 'person' : 'people'}
          </Button>
        ) : null}
        <Button leftSection={<IconPlus {...ICON} />} onClick={() => setEdit({})}>
          Add position
        </Button>
      </PageToolbar>

      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {d ? (
        <StatStrip
          stats={[
            { key: 't', label: 'Positions', value: d.summary.total - d.summary.closed },
            { key: 'f', label: 'Filled', value: d.summary.filled },
            { key: 'v', label: 'Vacant', value: d.summary.vacant, tone: d.summary.vacant ? 'warn' : 'ok' },
            { key: 'z', label: 'Frozen', value: d.summary.frozen },
            { key: 'n', label: 'People without a position', value: d.withoutPosition, tone: d.withoutPosition ? 'warn' : 'ok' },
          ]}
        />
      ) : null}
      {d ? (
        <Paper withBorder p="sm" radius="md">
          <Switch
            label="Hiring needs a vacant position"
            description="When on, every hiring request must name the vacant position it fills, so nobody is hired outside the plan."
            checked={d.requireForHiring}
            onChange={async (e) => {
              const on = e.currentTarget.checked;
              try {
                q.setData(await jobs.positionRule(on));
                toast.ok(on ? 'Hiring now needs a vacant position.' : 'Hiring requests no longer need a position.');
              } catch (err) {
                toast.err(err);
              }
            }}
          />
        </Paper>
      ) : null}

      {d && !d.positions.length ? (
        <EmptyState
          icon={<IconArmchair size={20} stroke={1.6} />}
          title="No positions yet"
          hint="Start from your current staff: each person gets a position from their job title and department, reporting to their manager's."
          action={d.withoutPosition ? { label: 'Make positions from current staff', onClick: () => setSeed(true) } : undefined}
        />
      ) : null}

      {rows.length ? (
        <Paper withBorder radius="md" style={{ overflow: 'hidden' }}>
          <ScrollArea>
            <Table highlightOnHover verticalSpacing="xs" miw={860} stickyHeader>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Position</Table.Th>
                  <Table.Th>Department</Table.Th>
                  <Table.Th>Reports to</Table.Th>
                  <Table.Th>Held by</Table.Th>
                  <Table.Th ta="right">Budget a month</Table.Th>
                  <Table.Th ta="right">Pay now</Table.Th>
                  <Table.Th>Status</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((p) => (
                  <Table.Tr key={p.id} style={{ cursor: 'pointer' }} onClick={() => setEdit(p)}>
                    <Table.Td>
                      <Text size="sm" fw={600}>
                        {p.title}
                      </Text>
                      <Text size="xs" c="dimmed" ff="monospace">
                        {p.code}
                        {p.fte !== '1.00' ? ` · ${Number(p.fte)} FTE` : ''}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{p.department ?? '—'}</Text>
                      {p.branch ? (
                        <Text size="xs" c="dimmed">
                          {p.branch}
                        </Text>
                      ) : null}
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{p.reportsTo ?? '—'}</Text>
                    </Table.Td>
                    <Table.Td onClick={(e) => e.stopPropagation()}>
                      {p.holder && !p.holder.left ? (
                        <Group gap={6} wrap="nowrap">
                          <Text size="sm">{p.holder.name}</Text>
                          <Button size="compact-xs" variant="subtle" color="gray" onClick={() => setFill(p)}>
                            Change
                          </Button>
                        </Group>
                      ) : p.status === 'active' ? (
                        <Group gap={6} wrap="nowrap">
                          <Badge color="orange" variant="light">
                            {p.holder?.left ? `Vacant (${p.holder.name} left)` : 'Vacant'}
                          </Badge>
                          <Button size="compact-xs" variant="light" onClick={() => setFill(p)}>
                            Fill
                          </Button>
                          {p.openRequests ? (
                            <Badge size="xs" variant="light" color="blue">
                              hiring
                            </Badge>
                          ) : (
                            <Button size="compact-xs" variant="subtle" component={Link} to={`/hiring/requisitions?position=${p.id}`}>
                              Hire
                            </Button>
                          )}
                        </Group>
                      ) : (
                        <Text size="sm" c="dimmed">
                          —
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td ta="right" className="num">
                      {money(p.budgetMonthly)}
                    </Table.Td>
                    <Table.Td ta="right" className="num">
                      <Text size="sm" c={p.pay && p.budgetMonthly && Number(p.pay) > Number(p.budgetMonthly) ? 'red' : undefined}>
                        {money(p.pay)}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={POSITION_STATUS[p.status]?.color}>
                        {POSITION_STATUS[p.status]?.label ?? p.status}
                      </Badge>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      ) : d?.positions.length ? (
        <Text size="sm" c="dimmed">
          No position matches.
        </Text>
      ) : null}

      {edit ? (
        <PositionModal
          row={edit}
          opts={opts}
          onClose={() => setEdit(null)}
          onSaved={() => {
            setEdit(null);
            void q.reload();
          }}
        />
      ) : null}
      {fill ? (
        <FillModal
          row={fill}
          onClose={() => setFill(null)}
          onSaved={() => {
            setFill(null);
            void q.reload();
          }}
        />
      ) : null}
      <ConfirmDialog
        opened={seed}
        onClose={() => setSeed(false)}
        color="brand"
        title="Make positions from current staff?"
        message={`${d?.withoutPosition ?? 0} people without a position each get one, from their current job title, department, branch and cost centre. Each reports to their manager's position. You can edit them after.`}
        confirmLabel="Make positions"
        onConfirm={makeFromStaff}
      />
    </Stack>
  );
}

function PositionModal({ row, opts, onClose, onSaved }) {
  const [f, setF] = useState({
    code: row.code ?? '',
    title: row.title ?? '',
    designationId: row.designationId ?? null,
    orgUnitId: row.orgUnitId ?? null,
    branchId: row.branchId ?? null,
    costCentreId: row.costCentreId ?? null,
    reportsToId: row.reportsToId ?? null,
    fte: row.fte ? Number(row.fte) : 1,
    budgetMonthly: row.budgetMonthly ? Number(row.budgetMonthly) : '',
    status: row.status ?? 'active',
    note: row.note ?? '',
  });
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const set = (k) => (v) => setF((x) => ({ ...x, [k]: v }));
  const save = async () => {
    setBusy(true);
    try {
      const body = { ...f, fte: f.fte || 1, budgetMonthly: f.budgetMonthly === '' ? null : String(f.budgetMonthly), code: f.code || null };
      if (row.id) await jobs.updatePosition(row.id, body);
      else await jobs.createPosition(body);
      toast.ok('Saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    try {
      await jobs.deletePosition(row.id);
      toast.ok('Removed.');
      onSaved();
    } catch (e) {
      toast.err(e);
      setRemoving(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={row.id ? `Position ${row.code}` : 'Add a position'} size="lg" centered>
      <Stack>
        <Group grow align="flex-start">
          <TextInput label="Title" required value={f.title} onChange={(e) => set('title')(e.currentTarget.value)} data-autofocus />
          <TextInput
            label="Code"
            placeholder="Made for you (P-0001)"
            value={f.code}
            onChange={(e) => set('code')(e.currentTarget.value)}
            maw={180}
          />
        </Group>
        <Group grow align="flex-start">
          <Select label="Job title" searchable clearable data={opts.designations} value={f.designationId} onChange={set('designationId')} />
          <Select label="Department" searchable clearable data={opts.units} value={f.orgUnitId} onChange={set('orgUnitId')} />
        </Group>
        <Group grow align="flex-start">
          <Select label="Branch" searchable clearable data={opts.branches} value={f.branchId} onChange={set('branchId')} />
          <Select label="Cost centre" searchable clearable data={opts.costCentres} value={f.costCentreId} onChange={set('costCentreId')} />
        </Group>
        <Select
          label="Reports to"
          searchable
          clearable
          data={opts.positions.filter((p) => p.value !== row.id)}
          value={f.reportsToId}
          onChange={set('reportsToId')}
          nothingFoundMessage="No position matches"
        />
        <Group grow align="flex-start">
          <NumberInput label="Budget a month (Rs)" min={0} thousandSeparator="," value={f.budgetMonthly} onChange={set('budgetMonthly')} />
          <NumberInput
            label="FTE"
            description="1 = full time, 0.5 = half time"
            min={0.01}
            max={1}
            step={0.25}
            decimalScale={2}
            value={f.fte}
            onChange={set('fte')}
          />
        </Group>
        {row.id ? (
          <SegmentedControl
            value={f.status}
            onChange={set('status')}
            data={[
              { value: 'active', label: 'Active' },
              { value: 'frozen', label: 'Frozen (on hold)' },
              { value: 'closed', label: 'Closed' },
            ]}
          />
        ) : null}
        <Textarea label="Note" autosize minRows={2} value={f.note} onChange={(e) => set('note')(e.currentTarget.value)} />
        <Group justify="space-between">
          {row.id ? (
            <Button variant="subtle" color="red" onClick={() => setRemoving(true)}>
              Delete
            </Button>
          ) : (
            <span />
          )}
          <Group gap="xs">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={save} loading={busy} disabled={!f.title.trim()}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
      <ConfirmDialog
        opened={removing}
        onClose={() => setRemoving(false)}
        title="Delete this position?"
        message="Only a position made by mistake can be deleted. One that was used is closed instead."
        confirmLabel="Delete"
        onConfirm={remove}
      />
    </Modal>
  );
}

function FillModal({ row, onClose, onSaved }) {
  const [employeeId, setEmployeeId] = useState(row.holder && !row.holder.left ? row.holder.id : null);
  const [ask, setAsk] = useState(null);
  const [busy, setBusy] = useState(false);
  const save = async (move = false, clear = false) => {
    setBusy(true);
    try {
      await jobs.setHolder(row.id, { employeeId: clear ? null : employeeId, move });
      toast.ok(clear ? 'The position is vacant now.' : 'Saved.');
      onSaved();
    } catch (e) {
      // Already holds another position: offer to move them.
      if (String(e?.message ?? e).includes('Move them')) setAsk(String(e?.message ?? e));
      else toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={`Who holds ${row.code} ${row.title}?`} centered>
      <Stack>
        <EmployeePicker label="Person" value={employeeId} onChange={setEmployeeId} />
        {ask ? (
          <Alert color="orange">
            <Stack gap="xs">
              <Text size="sm">{ask}</Text>
              <Group>
                <Button size="xs" onClick={() => void save(true)} loading={busy}>
                  Move them here
                </Button>
              </Group>
            </Stack>
          </Alert>
        ) : null}
        <Group justify="space-between">
          {row.holder ? (
            <Button variant="subtle" color="red" onClick={() => void save(false, true)} loading={busy}>
              Make vacant
            </Button>
          ) : (
            <span />
          )}
          <Group gap="xs">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={() => void save()} loading={busy} disabled={!employeeId}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}
