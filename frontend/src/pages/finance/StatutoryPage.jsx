import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  ScrollArea,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Tooltip,
} from '@mantine/core';
import { IconAlertTriangle, IconCalendarDue, IconDownload, IconPlus, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { DEPOSIT_STATUS, finance, money } from '../../api/finance';
import { SectionTitle } from '../../components/PageHeader';
import { fmtDate, todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

/** Deadlines first, then the fiscal year's register: what each month withheld or contributed and what was deposited. */
export default function StatutoryPage() {
  const cal = useQuery(() => finance.calendar(), []);
  const [fy, setFy] = useState(null);
  const reg = useQuery(() => finance.statutory(fy), [fy]);
  const [deposit, setDeposit] = useState(null);
  const data = reg.data;
  const start = data?.startYear;

  const reload = () => Promise.all([cal.reload(), reg.reload()]);

  return (
    <Stack gap="md">
      <SectionTitle hint="Deposits are due by the 25th of the following Nepali month. Confirm each fund's deadline with your accountant.">
        Statutory deposits and deadlines
      </SectionTitle>

      <Paper withBorder radius="md" p="md">
        <Group gap="xs" mb="xs">
          <IconCalendarDue size={18} />
          <Text fw={600}>Coming up</Text>
        </Group>
        {cal.loading ? null : (cal.data?.items ?? []).length ? (
          <Stack gap={6}>
            {cal.data.items.map((i, n) => (
              <Group key={n} justify="space-between" wrap="nowrap">
                <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                  {i.status === 'overdue' ? <IconAlertTriangle size={16} color="var(--mantine-color-red-6)" /> : null}
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" fw={500}>
                      {i.title}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {i.detail}
                    </Text>
                  </div>
                </Group>
                <Group gap="xs" wrap="nowrap">
                  <Text size="xs" c={i.status === 'overdue' ? 'red' : 'dimmed'}>
                    {i.status === 'overdue' ? `${-i.daysLeft} days overdue` : i.daysLeft === 0 ? 'today' : `in ${i.daysLeft} days`} ·{' '}
                    {fmtDate(i.dueOn)}
                  </Text>
                  {i.kind === 'payroll' ? (
                    <Button component={Link} to={i.link} size="compact-xs" variant="light">
                      Open payroll
                    </Button>
                  ) : null}
                </Group>
              </Group>
            ))}
          </Stack>
        ) : (
          <Text size="sm" c="dimmed">
            Nothing due. Every locked month is deposited.
          </Text>
        )}
      </Paper>

      <Group justify="space-between">
        <Text fw={600}>Fiscal year {data?.fiscalYear ?? ''}</Text>
        {start ? (
          <Group gap="xs">
            <Button size="xs" variant="default" onClick={() => setFy(start - 1)}>
              Previous year
            </Button>
            <Button size="xs" variant="default" onClick={() => setFy(start + 1)}>
              Next year
            </Button>
          </Group>
        ) : null}
      </Group>
      {reg.error ? <Alert color="red">{reg.error}</Alert> : null}
      <Paper withBorder radius="md">
        <ScrollArea>
          <Table verticalSpacing="xs" miw={860}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Month</Table.Th>
                <Table.Th>Due</Table.Th>
                {['TDS', 'SSF', 'Provident fund', 'CIT'].map((k) => (
                  <Table.Th key={k} ta="right">
                    {k}
                  </Table.Th>
                ))}
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {(data?.months ?? []).map((m) => {
                const any = m.kinds.some((k) => k.status !== 'nothing');
                return (
                  <Table.Tr key={`${m.bsYear}-${m.bsMonth}`} style={{ opacity: any ? 1 : 0.55 }}>
                    <Table.Td>
                      <Text size="sm" fw={500}>
                        {m.label}
                      </Text>
                      {m.deposits.length ? (
                        <Stack gap={0}>
                          {m.deposits.map((d) => (
                            <Group key={d.id} gap={4} wrap="nowrap">
                              <Text size="xs" c="dimmed">
                                {d.kind.toUpperCase()} {money(d.amount)} on {d.depositedOn} · {d.reference}
                              </Text>
                              <Tooltip label="Remove this deposit (recorded by mistake)">
                                <IconTrash
                                  size={12}
                                  style={{ cursor: 'pointer', color: 'var(--mantine-color-red-6)' }}
                                  onClick={async () => {
                                    try {
                                      await finance.deleteDeposit(d.id);
                                      toast.ok('Deposit removed.');
                                      await reload();
                                    } catch (e) {
                                      toast.err(e);
                                    }
                                  }}
                                />
                              </Tooltip>
                            </Group>
                          ))}
                        </Stack>
                      ) : null}
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs">{fmtDate(m.dueOn)}</Text>
                    </Table.Td>
                    {m.kinds.map((k) => (
                      <Table.Td key={k.kind} ta="right">
                        {k.status === 'nothing' ? (
                          <Text size="xs" c="dimmed">
                            —
                          </Text>
                        ) : (
                          <Stack gap={2} align="flex-end">
                            <Text size="sm">{money(k.payable)}</Text>
                            <Badge size="xs" variant="light" color={DEPOSIT_STATUS[k.status].color}>
                              {DEPOSIT_STATUS[k.status].label}
                            </Badge>
                          </Stack>
                        )}
                      </Table.Td>
                    ))}
                    <Table.Td>
                      {any ? (
                        <Group gap={4} wrap="nowrap" justify="flex-end">
                          <Button size="compact-xs" variant="light" leftSection={<IconPlus size={12} />} onClick={() => setDeposit(m)}>
                            Deposit
                          </Button>
                          <Tooltip label="e-TDS worksheet (CSV): check columns against the IRD template before uploading">
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              leftSection={<IconDownload size={12} />}
                              onClick={() => finance.etds(m.bsYear, m.bsMonth).catch((e) => toast.err(e))}
                            >
                              e-TDS
                            </Button>
                          </Tooltip>
                        </Group>
                      ) : null}
                    </Table.Td>
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
      {deposit ? (
        <DepositModal
          month={deposit}
          onClose={() => setDeposit(null)}
          onSaved={async () => {
            setDeposit(null);
            await reload();
          }}
        />
      ) : null}
    </Stack>
  );
}

function DepositModal({ month, onClose, onSaved }) {
  const open = month.kinds.filter((k) => k.status !== 'nothing' && k.status !== 'deposited');
  const first = open[0] ?? month.kinds.find((k) => k.status !== 'nothing');
  const [kind, setKind] = useState(first?.kind ?? 'tds');
  const left = (k) => Math.max(0, Number(k.payable) - Number(k.deposited));
  const [amount, setAmount] = useState(first ? left(first) : 0);
  const [on, setOn] = useState(todayNpt());
  const [reference, setReference] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await finance.recordDeposit({
        bsYear: month.bsYear,
        bsMonth: month.bsMonth,
        kind,
        amount: Number(amount).toFixed(2),
        depositedOn: on,
        reference: reference.trim(),
      });
      toast.ok('Deposit recorded.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={`Record a deposit for ${month.label}`} centered>
      <Stack>
        <Select
          label="What"
          data={month.kinds
            .filter((k) => k.status !== 'nothing')
            .map((k) => ({ value: k.kind, label: `${k.label} (payable ${money(k.payable)})` }))}
          value={kind}
          onChange={(v) => {
            setKind(v);
            const k = month.kinds.find((x) => x.kind === v);
            if (k) setAmount(left(k));
          }}
          allowDeselect={false}
        />
        <NumberInput label="Amount (Rs)" value={amount} onChange={setAmount} min={0.01} decimalScale={2} thousandSeparator="," />
        <TextInput label="Deposited on" type="date" value={on} onChange={(e) => setOn(e.currentTarget.value)} />
        <TextInput
          label="Reference"
          description="Voucher or transaction number from the bank or IRD"
          value={reference}
          onChange={(e) => setReference(e.currentTarget.value)}
          maxLength={120}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!reference.trim() || !(Number(amount) > 0) || !on}>
            Record deposit
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
