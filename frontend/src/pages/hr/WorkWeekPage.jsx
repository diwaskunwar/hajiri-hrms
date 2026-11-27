import {
  Alert,
  Badge,
  Button,
  Checkbox,
  Group,
  Loader,
  MultiSelect,
  Paper,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
} from '@mantine/core';
import { IconCalendarCog, IconUsersGroup } from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { employees as empApi, settings as settingsApi, shifts as shiftsApi } from '../../api';
import { workWeekApi } from '../../api/preferences';
import { PageHeader } from '../../components/PageHeader';
import { useQuery } from '../../lib/useQuery';
import { toast } from '../../lib/toast';

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const listOf = (d, key) => (Array.isArray(d) ? d : (d?.[key] ?? []));

/** Seven day boxes: the weekly days off. */
function DaysOff({ value, onChange, label }) {
  return (
    <Checkbox.Group value={(value ?? []).map(String)} onChange={(v) => onChange(v.map(Number).sort())} label={label}>
      <Group gap="xs" mt={6}>
        {DAYS.map((d, i) => (
          <Checkbox key={d} value={String(i)} label={d} />
        ))}
      </Group>
    </Checkbox.Group>
  );
}

/**
 * Settings > Work week. Company-wide first: the weekly days off and shift every new employee starts with, with
 * optional branch defaults. Then per person, changed on their record or here for a whole group at once.
 */
export default function WorkWeekPage() {
  const ov = useQuery(() => workWeekApi.overview(), []);
  const shiftQ = useQuery(() => shiftsApi.list(), []);
  const branchQ = useQuery(() => settingsApi.branches(), []);
  const unitQ = useQuery(() => settingsApi.orgUnits(), []);
  const peopleQ = useQuery(() => empApi.list({ status: 'active' }), []);
  const [defs, setDefs] = useState(null);
  const [saving, setSaving] = useState(false);

  const shiftOpts = listOf(shiftQ.data, 'shifts').map((s) => ({ value: s.id, label: `${s.name_en} (${s.code})` }));
  const branches = listOf(branchQ.data, 'branches');
  const unitOpts = listOf(unitQ.data, 'orgUnits').map((u) => ({ value: u.id, label: u.name_en }));
  const peopleOpts = (peopleQ.data?.employees ?? []).map((e) => ({ value: e.id, label: `${e.name_en} (${e.emp_code})` }));

  useEffect(() => {
    if (ov.data && !defs) setDefs({ weeklyOffDays: [6], defaultShiftId: null, branches: {}, ...ov.data.defaults });
  }, [ov.data, defs]);

  const saveDefaults = async () => {
    setSaving(true);
    try {
      await workWeekApi.saveDefaults(defs);
      toast.ok('New employees will start with these.', 'Defaults saved');
      ov.reload();
    } catch (e) {
      toast.err(e);
    } finally {
      setSaving(false);
    }
  };

  if (!ov.data || !defs)
    return (
      <Group justify="center" py="xl">
        <Loader size="sm" />
      </Group>
    );
  const o = ov.data;
  const setBranch = (id, patch) =>
    setDefs((d) => {
      const cur = { ...(d.branches[id] ?? {}), ...patch };
      const b = { ...d.branches };
      if (cur.weeklyOffDays == null && !cur.defaultShiftId) delete b[id];
      else b[id] = cur;
      return { ...d, branches: b };
    });

  return (
    <Stack gap="md">
      <PageHeader
        title="Work week"
        subtitle="Set the weekly days off and shift for the whole company first. Branches and single people can then differ."
      />

      <SimpleGrid cols={{ base: 1, md: 3 }} spacing="md">
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed" fw={600} tt="uppercase">
            People
          </Text>
          <Text fz={28} fw={700}>
            {o.people}
          </Text>
        </Paper>
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed" fw={600} tt="uppercase" mb={6}>
            Weekly days off
          </Text>
          <Stack gap={4}>
            {o.patterns.slice(0, 4).map((p) => (
              <Group key={p.label} justify="space-between">
                <Text size="sm">{p.label}</Text>
                <Badge variant="light">{p.count}</Badge>
              </Group>
            ))}
          </Stack>
        </Paper>
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed" fw={600} tt="uppercase" mb={6}>
            Shifts today
          </Text>
          <Stack gap={4}>
            {o.shifts.slice(0, 4).map((s) => (
              <Group key={s.shiftId ?? 'none'} justify="space-between">
                <Text size="sm">{s.name}</Text>
                <Badge variant="light" color="gray">
                  {s.count}
                </Badge>
              </Group>
            ))}
          </Stack>
        </Paper>
      </SimpleGrid>

      <Paper withBorder p="lg">
        <Group justify="space-between" mb="md" wrap="wrap">
          <div>
            <Group gap={8}>
              <IconCalendarCog size={18} />
              <Text fw={600}>What new employees start with</Text>
            </Group>
            <Text size="sm" c="dimmed">
              Used when someone is added by hand, imported or hired. Their own record can still be changed later.
            </Text>
          </div>
          <Button onClick={() => void saveDefaults()} loading={saving}>
            Save defaults
          </Button>
        </Group>
        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
          <DaysOff label="Weekly days off for the company" value={defs.weeklyOffDays} onChange={(v) => setDefs((d) => ({ ...d, weeklyOffDays: v }))} />
          <Select
            label="Shift for the company"
            placeholder="No default shift"
            clearable
            data={shiftOpts}
            value={defs.defaultShiftId}
            onChange={(v) => setDefs((d) => ({ ...d, defaultShiftId: v }))}
          />
        </SimpleGrid>
        {branches.length ? (
          <Table.ScrollContainer minWidth={640} mt="lg">
            <Table verticalSpacing={8}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Branch</Table.Th>
                  <Table.Th>Weekly days off</Table.Th>
                  <Table.Th>Shift</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {branches.map((b) => {
                  const own = defs.branches[b.id] ?? {};
                  const sameDays = own.weeklyOffDays == null;
                  return (
                    <Table.Tr key={b.id}>
                      <Table.Td>
                        <Text size="sm" fw={500}>
                          {b.name_en}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Stack gap={4}>
                          <SegmentedControl
                            size="xs"
                            value={sameDays ? 'company' : 'own'}
                            onChange={(v) => setBranch(b.id, { weeklyOffDays: v === 'company' ? null : defs.weeklyOffDays })}
                            data={[
                              { value: 'company', label: 'Same as company' },
                              { value: 'own', label: 'Own days' },
                            ]}
                          />
                          {sameDays ? null : <DaysOff value={own.weeklyOffDays} onChange={(v) => setBranch(b.id, { weeklyOffDays: v })} />}
                        </Stack>
                      </Table.Td>
                      <Table.Td>
                        <Select
                          size="xs"
                          placeholder="Same as company"
                          clearable
                          data={shiftOpts}
                          value={own.defaultShiftId ?? null}
                          onChange={(v) => setBranch(b.id, { defaultShiftId: v })}
                        />
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        ) : null}
      </Paper>

      <ChangeGroup shiftOpts={shiftOpts} branchOpts={branches.map((b) => ({ value: b.id, label: b.name_en }))} unitOpts={unitOpts} peopleOpts={peopleOpts} onDone={ov.reload} />

      <Paper withBorder p="lg">
        <Text fw={600}>People who differ from their default ({o.differsCount})</Text>
        <Text size="sm" c="dimmed" mb="sm">
          Usually on purpose (a night guard, a part-timer). Open a person to change only them.
        </Text>
        {o.differs.length ? (
          <Table.ScrollContainer minWidth={560}>
            <Table verticalSpacing={6}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Person</Table.Th>
                  <Table.Th>Branch</Table.Th>
                  <Table.Th>Differs in</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {o.differs.slice(0, 100).map((p) => (
                  <Table.Tr key={p.id}>
                    <Table.Td>
                      <Text component={Link} to={`/employees/${p.id}`} size="sm" c="brand" fw={500}>
                        {p.name}
                      </Text>{' '}
                      <Text span size="xs" c="dimmed">
                        {p.empCode}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{p.branch ?? '—'}</Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{p.differences.join(' · ')}</Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        ) : (
          <Text size="sm" c="dimmed">
            Everyone follows their default.
          </Text>
        )}
      </Paper>
    </Stack>
  );
}

/** Give a group the same weekly days off and/or shift: check how many people change, then apply. */
function ChangeGroup({ shiftOpts, branchOpts, unitOpts, peopleOpts, onDone }) {
  const [who, setWho] = useState('everyone');
  const [branchIds, setBranchIds] = useState([]);
  const [orgUnitIds, setOrgUnitIds] = useState([]);
  const [employeeIds, setEmployeeIds] = useState([]);
  const [setDays, setSetDays] = useState(true);
  const [days, setDays_] = useState([6]);
  const [shiftId, setShiftId] = useState(null);
  const [recountFrom, setRecountFrom] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);

  const body = useMemo(
    () => ({
      everyone: who === 'everyone',
      branchIds: who === 'branches' ? branchIds : [],
      orgUnitIds: who === 'departments' ? orgUnitIds : [],
      employeeIds: who === 'people' ? employeeIds : [],
      weeklyOffDays: setDays ? days : null,
      shiftId: shiftId || null,
      recountFrom: recountFrom || null,
    }),
    [who, branchIds, orgUnitIds, employeeIds, setDays, days, shiftId, recountFrom],
  );
  useEffect(() => setPreview(null), [body]);

  const run = async (dryRun) => {
    setBusy(true);
    try {
      const r = await workWeekApi.apply({ ...body, dryRun });
      if (dryRun) setPreview(r);
      else {
        toast.ok(
          `${r.changing} ${r.changing === 1 ? 'person' : 'people'} changed.${r.recountQueued ? ' Past days are being recounted.' : ''}`,
          'Work week updated',
        );
        setPreview(null);
        onDone();
      }
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Paper withBorder p="lg">
      <Group gap={8}>
        <IconUsersGroup size={18} />
        <Text fw={600}>Change a group</Text>
      </Group>
      <Text size="sm" c="dimmed" mb="md">
        Give many people the same weekly days off or shift at once. Each change goes into their history.
      </Text>
      <Stack gap="md">
        <SegmentedControl
          value={who}
          onChange={setWho}
          data={[
            { value: 'everyone', label: 'Everyone' },
            { value: 'branches', label: 'Branches' },
            { value: 'departments', label: 'Departments' },
            { value: 'people', label: 'Chosen people' },
          ]}
        />
        {who === 'branches' ? <MultiSelect label="Branches" data={branchOpts} value={branchIds} onChange={setBranchIds} searchable /> : null}
        {who === 'departments' ? <MultiSelect label="Departments" data={unitOpts} value={orgUnitIds} onChange={setOrgUnitIds} searchable /> : null}
        {who === 'people' ? <MultiSelect label="People" data={peopleOpts} value={employeeIds} onChange={setEmployeeIds} searchable limit={50} /> : null}
        <Checkbox checked={setDays} onChange={(e) => setSetDays(e.currentTarget.checked)} label="Change weekly days off" />
        {setDays ? <DaysOff value={days} onChange={setDays_} /> : null}
        <Select label="Change shift to" placeholder="Keep each person's shift" clearable data={shiftOpts} value={shiftId} onChange={setShiftId} />
        <TextInput
          type="date"
          label="Also recount days already counted, from"
          description="Optional, up to 62 days back. Days locked for payroll stay as they are."
          value={recountFrom ?? ''}
          onChange={(e) => setRecountFrom(e.currentTarget.value || null)}
          max={new Date().toISOString().slice(0, 10)}
          maw={320}
        />
        {preview ? (
          <Alert color={preview.changing ? 'blue' : 'gray'} variant="light">
            {preview.changing
              ? `${preview.changing} of ${preview.matched} people will change: ${preview.names.join(', ')}${preview.changing > preview.names.length ? '…' : ''}`
              : `Nobody changes: the ${preview.matched} people chosen already have this.`}
          </Alert>
        ) : null}
        <Group>
          <Button variant="default" onClick={() => void run(true)} loading={busy && !preview}>
            Check who changes
          </Button>
          <Button onClick={() => void run(false)} disabled={!preview || !preview.changing} loading={busy && !!preview}>
            Apply to {preview?.changing ?? 0} {preview?.changing === 1 ? 'person' : 'people'}
          </Button>
        </Group>
      </Stack>
    </Paper>
  );
}
