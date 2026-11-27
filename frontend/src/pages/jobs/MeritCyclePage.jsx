import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  ScrollArea,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
} from '@mantine/core';
import { IconAlertTriangle, IconCheck, IconPlayerPlay, IconRefresh, IconSend } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { payroll as payApi } from '../../api';
import { CYCLE_STATUS, jobs, money } from '../../api/jobs';
import { useAuth } from '../../auth/AuthProvider';
import { BsMonthPicker } from '../../components/BsDatePicker';
import { PageHeader } from '../../components/PageHeader';
import { bsMonthLabel, fmtDate, safeAdToBs, todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** One merit cycle: matrix, proposals, approval, applying, and the arrears run for locked months. */
export default function MeritCyclePage() {
  const { id } = useParams();
  const nav = useNavigate();
  const { user } = useAuth();
  const q = useQuery(() => jobs.cycle(id), [id]);
  const [busy, setBusy] = useState(null);
  const [arrears, setArrears] = useState(false);
  const d = q.data;
  const c = d?.cycle;

  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      const r = await fn();
      if (ok) toast.ok(typeof ok === 'function' ? ok(r) : ok);
      await q.reload();
      return r;
    } catch (e) {
      toast.err(e);
      return null;
    } finally {
      setBusy(null);
    }
  };

  if (q.error) return <Alert color="red">{q.error}</Alert>;
  if (!c) return null;
  const draft = c.status === 'draft';
  const s = d.summary;
  const mine = c.submittedBy === user?.id;

  return (
    <Stack gap="md">
      <PageHeader
        back={{ to: '/jobs/merit', label: 'Merit cycles' }}
        title={c.name}
        subtitle={`Effective from ${fmtDate(c.effectiveFrom)} · budget ${Number(c.budgetPct)}% of monthly basic`}
        actions={
          <Badge size="lg" variant="light" color={CYCLE_STATUS[c.status].color}>
            {CYCLE_STATUS[c.status].label}
          </Badge>
        }
      />

      <SimpleGrid cols={{ base: 2, sm: 4 }}>
        <Stat label="People" value={s.people} hint={`${s.raised} with a raise`} />
        <Stat label="Monthly basic now" value={money(s.currentMonthly)} />
        <Stat label="Increase a month" value={money(s.increaseMonthly)} hint={s.spentPct ? `${s.spentPct}% of basic` : null} />
        <Stat
          label="Budget a month"
          value={money(s.budgetMonthly)}
          hint={s.overBudget ? 'over budget' : 'within budget'}
          color={s.overBudget ? 'red' : 'green'}
        />
      </SimpleGrid>

      {draft ? <MatrixEditor cycle={c} onSaved={q.reload} /> : null}

      <Group>
        {draft ? (
          <>
            <Button
              leftSection={<IconRefresh size={16} />}
              variant={d.proposals.length ? 'default' : 'filled'}
              loading={busy === 'build'}
              onClick={() => act('build', () => jobs.cycleAction(id, 'build'), 'Proposals built from the matrix.')}
            >
              {d.proposals.length ? 'Rebuild proposals' : 'Build proposals'}
            </Button>
            <Button
              leftSection={<IconSend size={16} />}
              disabled={!d.proposals.length}
              loading={busy === 'submit'}
              onClick={() => act('submit', () => jobs.cycleAction(id, 'submit'), 'Sent for approval.')}
            >
              Submit for approval
            </Button>
          </>
        ) : null}
        {c.status === 'submitted' ? (
          <>
            <Button
              leftSection={<IconCheck size={16} />}
              disabled={mine}
              loading={busy === 'approve'}
              onClick={() => act('approve', () => jobs.cycleAction(id, 'approve'), 'Approved.')}
            >
              Approve
            </Button>
            <Button
              variant="default"
              loading={busy === 'back'}
              onClick={() => act('back', () => jobs.cycleAction(id, 'send-back', { reason: 'Changes needed' }), 'Sent back to draft.')}
            >
              Send back
            </Button>
            {mine ? (
              <Text size="sm" c="dimmed">
                You submitted it: another HR or payroll user approves.
              </Text>
            ) : null}
          </>
        ) : null}
        {c.status === 'approved' ? (
          <Button
            leftSection={<IconPlayerPlay size={16} />}
            loading={busy === 'apply'}
            onClick={() =>
              act(
                'apply',
                () => jobs.cycleAction(id, 'apply'),
                (r) => `Salaries revised.${r.skipped?.length ? ` ${r.skipped.length} skipped (see below).` : ''}`,
              )
            }
          >
            Apply the new salaries
          </Button>
        ) : null}
        {['draft', 'submitted', 'approved'].includes(c.status) ? (
          <Button
            variant="subtle"
            color="red"
            loading={busy === 'cancel'}
            onClick={() => act('cancel', () => jobs.cycleAction(id, 'cancel'), 'Cancelled.')}
          >
            Cancel cycle
          </Button>
        ) : null}
      </Group>

      {d.arrears?.needed ? (
        <Alert color="orange" variant="light" icon={<IconAlertTriangle size={18} />} title="Some of this raise falls in pay already locked">
          <Stack gap="xs">
            <Text size="sm">
              {d.arrears.runs.map((r) => bsMonthLabel(r.bsYear, r.bsMonth)).join(', ')} paid the old salary. An arrears run pays the
              difference to the {d.arrears.employeeIds.length} people raised.
            </Text>
            <Button size="xs" style={{ alignSelf: 'flex-start' }} onClick={() => setArrears(true)}>
              Make the arrears run
            </Button>
          </Stack>
        </Alert>
      ) : null}

      <Paper withBorder radius="md">
        <ScrollArea>
          <Table verticalSpacing="xs" miw={900}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Employee</Table.Th>
                <Table.Th>Grade</Table.Th>
                <Table.Th ta="right">Rating</Table.Th>
                <Table.Th ta="right">Compa-ratio</Table.Th>
                <Table.Th ta="right">Current</Table.Th>
                <Table.Th ta="right">Suggested</Table.Th>
                <Table.Th ta="right" w={130}>
                  Increase
                </Table.Th>
                <Table.Th ta="right">New</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {d.proposals.map((p) => (
                <Table.Tr key={p.id}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {p.name}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {p.empCode}
                      {p.designation ? ` · ${p.designation}` : ''}
                      {p.basis !== 'monthly' ? ` · ${p.basis} wage` : ''}
                    </Text>
                  </Table.Td>
                  <Table.Td>{p.grade ?? '—'}</Table.Td>
                  <Table.Td ta="right">{p.rating ? Number(p.rating).toFixed(2) : <Text span size="xs" c="dimmed">none</Text>}</Table.Td>
                  <Table.Td ta="right">{p.compaRatio ? Number(p.compaRatio).toFixed(2) : '—'}</Table.Td>
                  <Table.Td ta="right">{money(p.currentAmount)}</Table.Td>
                  <Table.Td ta="right">{Number(p.suggestedPct)}%</Table.Td>
                  <Table.Td ta="right">
                    {draft ? (
                      <PctInput
                        value={p.proposedPct}
                        label={`Increase for ${p.name}`}
                        onCommit={(v) => act(`p${p.id}`, () => jobs.setProposal(id, p.id, { proposedPct: Number(v).toFixed(2) }))}
                      />
                    ) : (
                      `${Number(p.proposedPct)}%`
                    )}
                  </Table.Td>
                  <Table.Td ta="right">
                    <Text size="sm" fw={Number(p.proposedPct) ? 600 : 400}>
                      {money(p.newAmount)}
                    </Text>
                    {p.appliedAt ? (
                      <Badge size="xs" color="green" variant="light">
                        applied
                      </Badge>
                    ) : null}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
      {!d.proposals.length ? (
        <Text size="sm" c="dimmed">
          No proposals yet. Check the matrix, then build them: everyone active on the effective date with a salary in force is included.
        </Text>
      ) : null}
      {arrears ? (
        <ArrearsModal
          onClose={() => setArrears(false)}
          onMake={async (periodId) => {
            const r = await act('arrears', () => jobs.cycleAction(id, 'arrears-run', { periodId }), 'Arrears run created.');
            if (r?.runId) nav(`/payroll/runs/${r.runId}`);
          }}
          busy={busy === 'arrears'}
        />
      ) : null}
    </Stack>
  );
}

function Stat({ label, value, hint, color }) {
  return (
    <Paper withBorder radius="md" p="sm">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text fw={600} size="lg">
        {value}
      </Text>
      {hint ? (
        <Text size="xs" c={color ?? 'dimmed'}>
          {hint}
        </Text>
      ) : null}
    </Paper>
  );
}

function PctInput({ value, label, onCommit }) {
  const [v, setV] = useState(Number(value));
  useEffect(() => setV(Number(value)), [value]);
  return (
    <NumberInput
      size="xs"
      aria-label={label}
      value={v}
      onChange={setV}
      onBlur={() => Number(v) !== Number(value) && onCommit(v || 0)}
      onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
      min={0}
      max={100}
      decimalScale={2}
      suffix="%"
    />
  );
}

function MatrixEditor({ cycle, onSaved }) {
  const [m, setM] = useState(cycle.matrix);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const zones = m.zones;
  const heads = zones.length
    ? [`below ${zones[0]}`, ...zones.slice(1).map((z, i) => `${zones[i]} – ${z}`), `${zones[zones.length - 1]} and above`]
    : ['any'];
  const save = async () => {
    setBusy(true);
    try {
      await jobs.updateCycle(cycle.id, {
        name: cycle.name,
        perfCycleId: cycle.perfCycleId,
        effectiveFrom: cycle.effectiveFrom,
        budgetPct: cycle.budgetPct,
        note: cycle.note,
        matrix: m,
      });
      toast.ok('Matrix saved. Rebuild the proposals to use it.');
      setOpen(false);
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Paper withBorder radius="md" p="md">
      <Group justify="space-between" mb="xs">
        <div>
          <Text fw={600}>Merit matrix</Text>
          <Text size="xs" c="dimmed">
            Increase % by rating (rows) and compa-ratio zone (columns). Company policy: the starting values are only an example.
          </Text>
        </div>
        <Button size="xs" variant="default" onClick={() => setOpen(true)}>
          Edit matrix
        </Button>
      </Group>
      <MatrixTable m={m} heads={heads} />
      <Modal opened={open} onClose={() => setOpen(false)} title="Merit matrix" size="lg" centered>
        <Stack>
          <TextInput
            label="Compa-ratio boundaries"
            description="Comma-separated, ascending. Two boundaries make three columns."
            value={m.zones.join(', ')}
            onChange={(e) => {
              const zs = e.currentTarget.value
                .split(',')
                .map((x) => x.trim())
                .filter(Boolean);
              setM({ ...m, zones: zs, rows: m.rows.map((r) => ({ ...r, pct: Array.from({ length: zs.length + 1 }, (_, i) => r.pct[i] ?? '0') })) });
            }}
          />
          <Table withRowBorders={false}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Rating from</Table.Th>
                <Table.Th>Label</Table.Th>
                {heads.map((h) => (
                  <Table.Th key={h}>{h}</Table.Th>
                ))}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {m.rows.map((r, i) => {
                const setRow = (patch) => setM({ ...m, rows: m.rows.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
                return (
                  <Table.Tr key={i}>
                    <Table.Td>
                      <NumberInput size="xs" w={80} value={Number(r.minRating)} onChange={(v) => setRow({ minRating: String(v || 0) })} min={0} decimalScale={2} />
                    </Table.Td>
                    <Table.Td>
                      <TextInput size="xs" value={r.label} onChange={(e) => setRow({ label: e.currentTarget.value })} maxLength={60} />
                    </Table.Td>
                    {r.pct.map((p, k) => (
                      <Table.Td key={k}>
                        <NumberInput
                          size="xs"
                          w={80}
                          value={Number(p)}
                          onChange={(v) => setRow({ pct: r.pct.map((x, n) => (n === k ? String(v || 0) : x)) })}
                          min={0}
                          max={100}
                          decimalScale={2}
                          suffix="%"
                        />
                      </Table.Td>
                    ))}
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
          <NumberInput
            label="Increase for someone without a rating"
            value={Number(m.noRatingPct)}
            onChange={(v) => setM({ ...m, noRatingPct: String(v || 0) })}
            min={0}
            max={100}
            decimalScale={2}
            suffix="%"
            w={260}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button onClick={save} loading={busy}>
              Save matrix
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Paper>
  );
}

function MatrixTable({ m, heads }) {
  return (
    <ScrollArea>
      <Table withTableBorder withColumnBorders fz="xs" verticalSpacing={4} miw={420}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Rating</Table.Th>
            {heads.map((h) => (
              <Table.Th key={h} ta="center">
                {h}
              </Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {m.rows.map((r, i) => (
            <Table.Tr key={i}>
              <Table.Td>
                {Number(r.minRating).toFixed(1)}+ {r.label ? `· ${r.label}` : ''}
              </Table.Td>
              {r.pct.map((p, k) => (
                <Table.Td key={k} ta="center">
                  {Number(p)}%
                </Table.Td>
              ))}
            </Table.Tr>
          ))}
          <Table.Tr>
            <Table.Td c="dimmed">No rating</Table.Td>
            <Table.Td colSpan={heads.length} ta="center" c="dimmed">
              {Number(m.noRatingPct)}%
            </Table.Td>
          </Table.Tr>
        </Table.Tbody>
      </Table>
    </ScrollArea>
  );
}

function ArrearsModal({ onClose, onMake, busy }) {
  const bs = safeAdToBs(todayNpt());
  const [ym, setYm] = useState({ year: bs?.year ?? 2083, month: bs?.month ?? 1 });
  const make = async () => {
    try {
      const p = await payApi.createPeriod(ym.year, ym.month);
      await onMake(p.period.id);
    } catch (e) {
      toast.err(e);
    }
  };
  return (
    <Modal opened onClose={onClose} title="Arrears run" centered>
      <Stack>
        <Text size="sm" c="dimmed">
          The run works out, for each locked month since the effective date, what the new salary would have paid less what was paid, and
          pays the difference with tax and SSF on it.
        </Text>
        <BsMonthPicker label="Pay it in" value={ym} onChange={setYm} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={make} loading={busy}>
            Create arrears run
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
