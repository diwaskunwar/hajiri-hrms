import {
  ActionIcon,
  Alert,
  Badge,
  Group,
  Modal,
  NumberInput,
  Paper,
  ScrollArea,
  Stack,
  Table,
  Text,
  Textarea,
  Button,
  Tooltip,
} from '@mantine/core';
import { IconChevronLeft, IconChevronRight, IconPencil } from '@tabler/icons-react';
import { useState } from 'react';
import { jobs, money as rs } from '../../api/jobs';

// Nothing set or nothing to add up shows a dash, not "Rs 0".
const money = (v) => (v != null && Number(v) ? rs(v) : '—');
import { SectionTitle } from '../../components/PageHeader';
import { PageToolbar } from '../../components/PageToolbar';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/**
 * The headcount plan: per department and Nepali fiscal year, how many people and what monthly cost are planned, next to
 * the positions (filled, vacant, frozen), their budget and what the people in them are paid now.
 */
export default function HeadcountPlanPage() {
  const [fy, setFy] = useState(null);
  const q = useQuery(() => jobs.headcountPlan(fy), [fy]);
  const [edit, setEdit] = useState(null);
  const d = q.data;
  const year = d?.fiscalYear;

  return (
    <Stack gap="md">
      <SectionTitle hint="Set how many people each department should have this year and what they may cost a month. Positions and pay are compared with it.">
        Headcount plan
      </SectionTitle>
      <PageToolbar>
        <Group gap={4} wrap="nowrap">
          <ActionIcon variant="default" aria-label="Previous year" onClick={() => setFy((year ?? 0) - 1)} disabled={!year}>
            <IconChevronLeft size={16} stroke={1.6} />
          </ActionIcon>
          <Text fw={700} w={110} ta="center" className="num">
            FY {d?.label ?? '…'}
          </Text>
          <ActionIcon variant="default" aria-label="Next year" onClick={() => setFy((year ?? 0) + 1)} disabled={!year}>
            <IconChevronRight size={16} stroke={1.6} />
          </ActionIcon>
        </Group>
      </PageToolbar>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {d ? (
        <Paper withBorder radius="md" style={{ overflow: 'hidden' }}>
          <ScrollArea>
            <Table verticalSpacing="xs" miw={900} highlightOnHover stickyHeader>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Department</Table.Th>
                  <Table.Th ta="right">Planned</Table.Th>
                  <Table.Th ta="right">Positions</Table.Th>
                  <Table.Th ta="right">Filled</Table.Th>
                  <Table.Th ta="right">Vacant</Table.Th>
                  <Table.Th ta="right">People now</Table.Th>
                  <Table.Th ta="right">Planned cost a month</Table.Th>
                  <Table.Th ta="right">Position budgets</Table.Th>
                  <Table.Th ta="right">Pay now</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {d.lines.map((l) => {
                  const overCost = l.plannedCost && l.pay && Number(l.pay) > Number(l.plannedCost);
                  return (
                    <Table.Tr key={l.orgUnitId ?? 'none'}>
                      <Table.Td>
                        <Text size="sm" fw={600}>
                          {l.department}
                        </Text>
                        {l.note ? (
                          <Text size="xs" c="dimmed" lineClamp={1}>
                            {l.note}
                          </Text>
                        ) : null}
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        {l.planned ?? (
                          <Text span size="sm" c="dimmed">
                            not set
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          {l.positions}
                          {l.overPlan ? (
                            <Badge size="xs" color="red" variant="light">
                              over plan
                            </Badge>
                          ) : null}
                        </Group>
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        {l.filled}
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        <Text size="sm" c={l.vacant ? 'orange' : undefined}>
                          {l.vacant}
                        </Text>
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        {l.people}
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        {money(l.plannedCost)}
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        {money(l.budget)}
                      </Table.Td>
                      <Table.Td ta="right" className="num">
                        <Text size="sm" c={overCost ? 'red' : undefined}>
                          {money(l.pay)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        {l.orgUnitId ? (
                          <Tooltip label="Set the plan">
                            <ActionIcon
                              variant="subtle"
                              color="gray"
                              aria-label={`Set the plan for ${l.department}`}
                              onClick={() => setEdit(l)}
                            >
                              <IconPencil size={16} stroke={1.6} />
                            </ActionIcon>
                          </Tooltip>
                        ) : null}
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
              <Table.Tfoot>
                <Table.Tr>
                  <Table.Th>Total</Table.Th>
                  <Table.Th ta="right">{d.total.planned ?? '—'}</Table.Th>
                  <Table.Th ta="right">{d.total.positions}</Table.Th>
                  <Table.Th ta="right">{d.total.filled}</Table.Th>
                  <Table.Th ta="right">{d.total.vacant}</Table.Th>
                  <Table.Th ta="right">{d.total.people}</Table.Th>
                  <Table.Th ta="right">{money(d.total.plannedCost)}</Table.Th>
                  <Table.Th ta="right">{money(d.total.budget)}</Table.Th>
                  <Table.Th ta="right">{money(d.total.pay)}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Tfoot>
            </Table>
          </ScrollArea>
        </Paper>
      ) : null}
      <Text size="xs" c="dimmed">
        Pay now is the monthly salary in force today of the people in active positions (wage-rate staff are not included).
      </Text>
      {edit ? (
        <PlanModal
          line={edit}
          year={year}
          label={d?.label}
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

function PlanModal({ line, year, label, onClose, onSaved }) {
  const [headcount, setHeadcount] = useState(line.planned ?? line.positions ?? 0);
  const [cost, setCost] = useState(line.plannedCost ? Number(line.plannedCost) : '');
  const [note, setNote] = useState(line.note ?? '');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const r = await jobs.savePlan({
        orgUnitId: line.orgUnitId,
        fiscalYear: year,
        plannedHeadcount: Number(headcount) || 0,
        plannedMonthlyCost: cost === '' ? null : String(cost),
        note: note || null,
      });
      toast.ok('Plan saved.');
      onSaved(r);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={`${line.department}: plan for FY ${label}`} centered>
      <Stack>
        <NumberInput label="Planned headcount" min={0} max={100000} value={headcount} onChange={setHeadcount} data-autofocus />
        <NumberInput
          label="Planned cost a month (Rs)"
          description="Optional: the most this department's salaries should add up to each month."
          min={0}
          thousandSeparator=","
          value={cost}
          onChange={setCost}
        />
        <Textarea
          label="Note"
          placeholder="For example: two new site engineers from Shrawan"
          autosize
          minRows={2}
          value={note}
          onChange={(e) => setNote(e.currentTarget.value)}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
