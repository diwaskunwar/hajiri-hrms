import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Checkbox,
  Divider,
  Drawer,
  Group,
  Modal,
  Paper,
  ScrollArea,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { IconCash, IconCheck, IconPlus, IconSend, IconTrash, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { money } from '../../api/finance';
import { contractorsApi as api, PAYMENT_STATUS } from '../../api/contractors';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { todayNpt } from '../../lib/format';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';
import { PageToolbar } from '../../components/PageToolbar';

/** Paying labour suppliers and individual contractors: bills with VAT and TDS, two-person approval, payment. */
export default function ContractorsPage() {
  return (
    <Tabs defaultValue="payments" keepMounted={false}>
      <PageToolbar>
        <Tabs.List>
          <Tabs.Tab value="payments">Bills and payments</Tabs.Tab>
          <Tabs.Tab value="directory">Contractors</Tabs.Tab>
        </Tabs.List>
      </PageToolbar>
      <Tabs.Panel value="payments">
        <Payments />
      </Tabs.Panel>
      <Tabs.Panel value="directory">
        <Directory />
      </Tabs.Panel>
    </Tabs>
  );
}

function Tile({ label, value, sub }) {
  return (
    <Paper withBorder radius="md" p="sm">
      <Text size="xs" c="dimmed" tt="uppercase" fw={600}>
        {label}
      </Text>
      <Text fw={700} size="lg">
        {value}
      </Text>
      {sub ? (
        <Text size="xs" c="dimmed">
          {sub}
        </Text>
      ) : null}
    </Paper>
  );
}

function Payments() {
  const [status, setStatus] = useState('');
  const sum = useQuery(() => api.summary(), []);
  const q = useQuery(() => api.payments(status ? { status } : {}), [status]);
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState(null);
  const s = sum.data;
  const reload = () => Promise.all([sum.reload(), q.reload()]);
  return (
    <Stack gap="md">
      <SectionTitle
        hint="Bills from labour suppliers and contractors. VAT and TDS follow the approved statutory rules; someone other than the preparer approves and pays."
        actions={
          <Button leftSection={<IconPlus size={16} />} onClick={() => setCreating(true)}>
            New bill
          </Button>
        }
      >
        Contractor payments
      </SectionTitle>
      {s ? (
        <SimpleGrid cols={{ base: 2, md: 5 }}>
          <Tile label="Drafts" value={s.drafts.count} sub={money(s.drafts.amount)} />
          <Tile label="Waiting approval" value={s.pending.count} sub={money(s.pending.amount)} />
          <Tile label="To pay" value={s.toPay.count} sub={money(s.toPay.amount)} />
          <Tile label="Paid this month" value={s.paidThisMonth.count} sub={money(s.paidThisMonth.amount)} />
          <Tile label="TDS this month" value={money(s.tdsThisMonth)} />
        </SimpleGrid>
      ) : null}
      <PageToolbar>
        <SegmentedControl
          size="xs"
          value={status}
          onChange={setStatus}
          data={[{ value: '', label: 'All' }, ...Object.entries(PAYMENT_STATUS).map(([value, v]) => ({ value, label: v.label }))]}
        />
      </PageToolbar>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      {!q.loading && !(Array.isArray(q.data) ? q.data : (q.data?.payments ?? [])).length ? (
        <EmptyState title="No bills yet" hint="Add a contractor under the Contractors tab, then enter their bill." />
      ) : (
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table highlightOnHover verticalSpacing="xs" miw={760}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Payee</Table.Th>
                  <Table.Th>Period</Table.Th>
                  <Table.Th ta="right">Gross</Table.Th>
                  <Table.Th ta="right">VAT</Table.Th>
                  <Table.Th ta="right">TDS</Table.Th>
                  <Table.Th ta="right">Net</Table.Th>
                  <Table.Th>Status</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {(q.data?.payments ?? []).map((p) => (
                  <Table.Tr key={p.id} style={{ cursor: 'pointer' }} onClick={() => setOpenId(p.id)}>
                    <Table.Td>
                      <Text size="sm" fw={500}>
                        {p.payee}
                      </Text>
                      {p.invoiceNo ? (
                        <Text size="xs" c="dimmed">
                          Bill {p.invoiceNo}
                        </Text>
                      ) : null}
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs">
                        {p.from} to {p.to}
                      </Text>
                    </Table.Td>
                    <Table.Td ta="right">{money(p.gross)}</Table.Td>
                    <Table.Td ta="right">{money(p.vat)}</Table.Td>
                    <Table.Td ta="right">{money(p.tds)}</Table.Td>
                    <Table.Td ta="right">
                      <Text fw={600} size="sm">
                        {money(p.net)}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={PAYMENT_STATUS[p.status]?.color}>
                        {PAYMENT_STATUS[p.status]?.label ?? p.status}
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
        <BillModal
          onClose={() => setCreating(false)}
          onSaved={async (p) => {
            setCreating(false);
            await reload();
            setOpenId(p.id);
          }}
        />
      ) : null}
      <PaymentDrawer id={openId} onClose={() => setOpenId(null)} onChanged={reload} />
    </Stack>
  );
}

const blankLine = () => ({ description: '', quantity: '', unit: '', rate: '' });

function BillModal({ onClose, onSaved }) {
  const dir = useQuery(() => api.directory(), []);
  const cats = useQuery(() => api.tdsCategories(), []);
  const [f, setF] = useState({
    contractorId: null,
    from: '',
    to: '',
    invoiceNo: '',
    invoiceDate: '',
    description: '',
    serviceCharge: '',
    tdsCategory: null,
  });
  const [lines, setLines] = useState([blankLine()]);
  const [busy, setBusy] = useState(false);
  const contractors = (dir.data?.contractors ?? []).filter((c) => c.status === 'active');
  const setLine = (i, patch) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const lineTotal = (l) => (Number(l.quantity) || 0) * (Number(l.rate) || 0);
  const gross = lines.reduce((a, l) => a + lineTotal(l), 0);

  const save = async () => {
    setBusy(true);
    try {
      const body = {
        contractorId: f.contractorId,
        from: f.from,
        to: f.to,
        invoiceNo: f.invoiceNo || null,
        invoiceDate: f.invoiceDate || null,
        description: f.description || null,
        serviceCharge: f.serviceCharge ? Number(f.serviceCharge).toFixed(2) : null,
        tdsCategory: f.tdsCategory || null,
        lines: lines
          .filter((l) => l.description.trim())
          .map((l) => ({
            description: l.description.trim(),
            quantity: l.quantity ? String(l.quantity) : null,
            unit: l.unit || null,
            rate: l.rate ? Number(l.rate).toFixed(2) : null,
          })),
      };
      const r = await api.create(body);
      toast.ok('Bill saved as a draft. Check the figures, then submit it for approval.');
      onSaved(r.payment ?? r);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal opened onClose={onClose} title={<Text fw={700}>New contractor bill</Text>} size="xl" centered>
      <Stack>
        <Group grow align="flex-start">
          <Select
            label="Contractor"
            required
            searchable
            data={contractors.map((c) => ({ value: c.id, label: `${c.name} (${c.code})` }))}
            value={f.contractorId}
            onChange={(v) => setF({ ...f, contractorId: v })}
            nothingFoundMessage="Add the contractor under the Contractors tab first"
          />
          <Select
            label="TDS category"
            clearable
            description="Leave empty to use the contractor's own"
            data={(cats.data?.categories ?? []).map((c) => ({ value: c.code, label: `${c.label}${c.rate ? ` (${c.rate}%)` : ''}` }))}
            value={f.tdsCategory}
            onChange={(v) => setF({ ...f, tdsCategory: v })}
          />
        </Group>
        <Group grow>
          <TextInput label="Work from" type="date" required value={f.from} onChange={(e) => setF({ ...f, from: e.currentTarget.value })} />
          <TextInput label="Work to" type="date" required value={f.to} onChange={(e) => setF({ ...f, to: e.currentTarget.value })} />
          <TextInput label="Bill number" value={f.invoiceNo} onChange={(e) => setF({ ...f, invoiceNo: e.currentTarget.value })} />
          <TextInput
            label="Bill date"
            type="date"
            value={f.invoiceDate}
            onChange={(e) => setF({ ...f, invoiceDate: e.currentTarget.value })}
          />
        </Group>
        <Divider label="Lines" labelPosition="left" />
        {lines.map((l, i) => (
          <Group key={i} gap="xs" wrap="nowrap" align="flex-end">
            <TextInput
              size="xs"
              label={i === 0 ? 'Description' : undefined}
              value={l.description}
              onChange={(e) => setLine(i, { description: e.currentTarget.value })}
              style={{ flex: 1 }}
              placeholder="Loading labour, 12 workers"
            />
            <TextInput
              size="xs"
              label={i === 0 ? 'Quantity' : undefined}
              w={90}
              value={l.quantity}
              onChange={(e) => setLine(i, { quantity: e.currentTarget.value })}
            />
            <TextInput
              size="xs"
              label={i === 0 ? 'Unit' : undefined}
              w={80}
              value={l.unit}
              onChange={(e) => setLine(i, { unit: e.currentTarget.value })}
              placeholder="days"
            />
            <TextInput
              size="xs"
              label={i === 0 ? 'Rate (Rs)' : undefined}
              w={110}
              value={l.rate}
              onChange={(e) => setLine(i, { rate: e.currentTarget.value })}
            />
            <Text size="xs" w={110} ta="right" pb={6}>
              {money(lineTotal(l))}
            </Text>
            <ActionIcon
              variant="subtle"
              color="red"
              disabled={lines.length === 1}
              onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}
              aria-label="Remove line"
            >
              <IconTrash size={14} />
            </ActionIcon>
          </Group>
        ))}
        <Group justify="space-between">
          <Button size="xs" variant="subtle" leftSection={<IconPlus size={14} />} onClick={() => setLines((ls) => [...ls, blankLine()])}>
            Add line
          </Button>
          <Text size="sm">
            Lines total <b>{money(gross)}</b> · VAT and TDS are worked out when saved
          </Text>
        </Group>
        <Group grow>
          <TextInput
            label="Service charge (Rs)"
            value={f.serviceCharge}
            onChange={(e) => setF({ ...f, serviceCharge: e.currentTarget.value })}
          />
          <TextInput label="Description" value={f.description} onChange={(e) => setF({ ...f, description: e.currentTarget.value })} />
        </Group>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!f.contractorId || !f.from || !f.to || !lines.some((l) => l.description.trim())}>
            Save draft
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function PaymentDrawer({ id, onClose, onChanged }) {
  const q = useQuery(() => (id ? api.payment(id) : Promise.resolve(null)), [id]);
  const p = q.data?.payment ?? q.data;
  const [busy, setBusy] = useState(null);
  const [paying, setPaying] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  const [pay, setPay] = useState({ method: 'bank', reference: '', paidOn: todayNpt() });

  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      await fn();
      toast.ok(ok);
      await Promise.all([q.reload(), onChanged()]);
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Drawer opened={!!id} onClose={onClose} position="right" size="lg" title={<Text fw={700}>{p?.payee ?? 'Bill'}</Text>}>
      {p && p.id ? (
        <Stack gap="md">
          <Group gap="xs">
            <Badge variant="light" color={PAYMENT_STATUS[p.status]?.color}>
              {PAYMENT_STATUS[p.status]?.label}
            </Badge>
            <Text size="sm" c="dimmed">
              {p.from} to {p.to}
              {p.invoiceNo ? ` · bill ${p.invoiceNo}` : ''}
            </Text>
          </Group>
          {(p.issues ?? []).length ? (
            <Alert color="yellow" title="Check before submitting">
              {p.issues.map((i, n) => (
                <Text size="sm" key={n}>
                  {i.message ?? i.text ?? JSON.stringify(i)}
                </Text>
              ))}
            </Alert>
          ) : null}
          <SimpleGrid cols={3}>
            <Tile label="Gross" value={money(p.gross)} />
            <Tile label="VAT" value={money(p.vat)} />
            <Tile label="TDS withheld" value={money(p.tds)} />
            <Tile label="Service charge" value={money(p.serviceCharge)} />
            <Tile label="Net to pay" value={money(p.net)} />
          </SimpleGrid>
          <Paper withBorder radius="md">
            <Table verticalSpacing={4} fz="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Line</Table.Th>
                  <Table.Th ta="right">Qty</Table.Th>
                  <Table.Th ta="right">Rate</Table.Th>
                  <Table.Th ta="right">Amount</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {(p.lines ?? []).map((l, i) => (
                  <Table.Tr key={l.id ?? i}>
                    <Table.Td>{l.description}</Table.Td>
                    <Table.Td ta="right">
                      {l.quantity ?? ''} {l.unit ?? ''}
                    </Table.Td>
                    <Table.Td ta="right">{l.rate ? money(l.rate) : ''}</Table.Td>
                    <Table.Td ta="right">{money(l.amount)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Paper>
          <Group gap="xs">
            {p.can?.submit ? (
              <Button
                size="xs"
                leftSection={<IconSend size={14} />}
                loading={busy === 'submit'}
                onClick={() => act('submit', () => api.submit(p.id), 'Submitted for approval.')}
              >
                Submit for approval
              </Button>
            ) : null}
            {p.can?.decide ? (
              <>
                <Button
                  size="xs"
                  color="green"
                  leftSection={<IconCheck size={14} />}
                  loading={busy === 'approve'}
                  onClick={() => act('approve', () => api.decide(p.id, 'approve'), 'Approved.')}
                >
                  Approve
                </Button>
                <Button size="xs" color="red" variant="light" onClick={() => setRejecting(true)}>
                  Reject
                </Button>
              </>
            ) : null}
            {p.can?.pay ? (
              <Button size="xs" leftSection={<IconCash size={14} />} onClick={() => setPaying(true)}>
                Record payment
              </Button>
            ) : null}
            {p.can?.cancel ? (
              <Button
                size="xs"
                variant="subtle"
                color="red"
                leftSection={<IconX size={14} />}
                loading={busy === 'cancel'}
                onClick={() => act('cancel', () => api.cancel(p.id), 'Cancelled.')}
              >
                Cancel bill
              </Button>
            ) : null}
          </Group>
          {p.youPrepared && p.status === 'pending' ? (
            <Text size="xs" c="dimmed">
              You prepared this bill, so someone else approves and pays it.
            </Text>
          ) : null}
          {p.paidOn ? (
            <Text size="sm">
              Paid on {p.paidOn} by {p.paymentMethod}
              {p.paymentRef ? ` (${p.paymentRef})` : ''}
            </Text>
          ) : null}
        </Stack>
      ) : null}
      <Modal opened={paying} onClose={() => setPaying(false)} title="Record payment" centered>
        <Stack>
          <Select
            label="Method"
            data={[
              { value: 'bank', label: 'Bank transfer' },
              { value: 'cheque', label: 'Cheque' },
              { value: 'cash', label: 'Cash' },
            ]}
            value={pay.method}
            onChange={(v) => setPay({ ...pay, method: v })}
            allowDeselect={false}
          />
          <TextInput label="Reference" value={pay.reference} onChange={(e) => setPay({ ...pay, reference: e.currentTarget.value })} />
          <TextInput label="Paid on" type="date" value={pay.paidOn} onChange={(e) => setPay({ ...pay, paidOn: e.currentTarget.value })} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setPaying(false)}>
              Cancel
            </Button>
            <Button
              loading={busy === 'pay'}
              onClick={() =>
                act(
                  'pay',
                  () => api.pay(p.id, { method: pay.method, reference: pay.reference || null, paidOn: pay.paidOn }),
                  'Payment recorded.',
                ).then(() => setPaying(false))
              }
            >
              Record payment
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal opened={rejecting} onClose={() => setRejecting(false)} title="Reject this bill?" centered>
        <Stack>
          <Textarea label="Reason" value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={500} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setRejecting(false)}>
              Cancel
            </Button>
            <Button
              color="red"
              loading={busy === 'reject'}
              onClick={() =>
                act('reject', () => api.decide(p.id, 'reject', reason.trim() || null), 'Rejected.').then(() => setRejecting(false))
              }
            >
              Reject
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Drawer>
  );
}

function Directory() {
  const q = useQuery(() => api.directory(), []);
  const [editing, setEditing] = useState(null);
  const rows = q.data?.contractors ?? [];
  return (
    <Stack gap="md">
      <SectionTitle
        hint="Labour suppliers and individual contractors, with their PAN, VAT registration, TDS category and bank details (the account number is stored encrypted)."
        actions={
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setEditing({})}>
            Add contractor
          </Button>
        }
      >
        Contractors
      </SectionTitle>
      {q.error ? <Alert color="red">{q.error}</Alert> : null}
      <Paper withBorder radius="md">
        <ScrollArea>
          <Table highlightOnHover verticalSpacing="xs" miw={640}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Code</Table.Th>
                <Table.Th>Name</Table.Th>
                <Table.Th>Kind</Table.Th>
                <Table.Th>PAN / VAT</Table.Th>
                <Table.Th>Bank</Table.Th>
                <Table.Th>Status</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((c) => (
                <Table.Tr key={c.id} style={{ cursor: 'pointer' }} onClick={() => setEditing(c)}>
                  <Table.Td ff="monospace">{c.code}</Table.Td>
                  <Table.Td>{c.name}</Table.Td>
                  <Table.Td>
                    <Text size="xs">{c.kind === 'individual' ? 'Individual' : 'Labour supplier'}</Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="xs">
                      {c.pan ?? '—'}
                      {c.vat_registered ? ` · VAT ${c.vat_no ?? ''}` : ''}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="xs">
                      {c.bank_name ? `${c.bank_name}${c.bank_account_last4 ? ` ••••${c.bank_account_last4}` : ''}` : '—'}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Badge size="sm" variant="light" color={c.status === 'active' ? 'green' : 'gray'}>
                      {c.status}
                    </Badge>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </ScrollArea>
      </Paper>
      {editing ? (
        <ContractorModal
          c={editing}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await q.reload();
          }}
        />
      ) : null}
    </Stack>
  );
}

function ContractorModal({ c, onClose, onSaved }) {
  const cats = useQuery(() => api.tdsCategories(), []);
  const [f, setF] = useState({
    code: c.code ?? '',
    name: c.name ?? '',
    kind: c.kind ?? 'labour_supplier',
    pan: c.pan ?? '',
    vatRegistered: !!c.vat_registered,
    vatNo: c.vat_no ?? '',
    tdsCategory: c.tds_category ?? null,
    bankName: c.bank_name ?? '',
    bankBranch: c.bank_branch ?? '',
    bankAccountName: c.bank_account_name ?? '',
    bankAccount: '',
    status: c.status ?? 'active',
  });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const body = {
        code: f.code.trim(),
        name: f.name.trim(),
        kind: f.kind,
        pan: f.pan || null,
        vatRegistered: f.vatRegistered,
        vatNo: f.vatRegistered ? f.vatNo || null : null,
        tdsCategory: f.tdsCategory || null,
        bankName: f.bankName || null,
        bankBranch: f.bankBranch || null,
        bankAccountName: f.bankAccountName || null,
        status: f.status,
        ...(f.bankAccount ? { bankAccount: f.bankAccount } : {}),
      };
      if (c.id) await api.updateContractor(c.id, body);
      else await api.createContractor(body);
      toast.ok('Contractor saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} title={c.id ? `Edit ${c.name}` : 'Add contractor'} size="lg" centered>
      <Stack>
        <Group grow>
          <TextInput label="Code" required value={f.code} onChange={(e) => setF({ ...f, code: e.currentTarget.value })} maxLength={20} />
          <TextInput label="Name" required value={f.name} onChange={(e) => setF({ ...f, name: e.currentTarget.value })} maxLength={200} />
        </Group>
        <Group grow>
          <Select
            label="Kind"
            data={[
              { value: 'labour_supplier', label: 'Labour supplier' },
              { value: 'individual', label: 'Individual contractor' },
            ]}
            value={f.kind}
            onChange={(v) => setF({ ...f, kind: v })}
            allowDeselect={false}
          />
          <TextInput label="PAN" description="9 digits" value={f.pan} onChange={(e) => setF({ ...f, pan: e.currentTarget.value })} />
        </Group>
        <Group grow align="flex-end">
          <Checkbox
            label="VAT registered"
            checked={f.vatRegistered}
            onChange={(e) => setF({ ...f, vatRegistered: e.currentTarget.checked })}
            mb={8}
          />
          <TextInput
            label="VAT number"
            disabled={!f.vatRegistered}
            value={f.vatNo}
            onChange={(e) => setF({ ...f, vatNo: e.currentTarget.value })}
          />
          <Select
            label="TDS category"
            clearable
            data={(cats.data?.categories ?? []).map((x) => ({ value: x.code, label: x.label }))}
            value={f.tdsCategory}
            onChange={(v) => setF({ ...f, tdsCategory: v })}
          />
        </Group>
        <Divider label="Bank" labelPosition="left" />
        <Group grow>
          <TextInput label="Bank" value={f.bankName} onChange={(e) => setF({ ...f, bankName: e.currentTarget.value })} />
          <TextInput label="Branch" value={f.bankBranch} onChange={(e) => setF({ ...f, bankBranch: e.currentTarget.value })} />
        </Group>
        <Group grow>
          <TextInput
            label="Account name"
            value={f.bankAccountName}
            onChange={(e) => setF({ ...f, bankAccountName: e.currentTarget.value })}
          />
          <TextInput
            label="Account number"
            placeholder={c.bank_account_last4 ? `•••• ${c.bank_account_last4} (type to replace)` : ''}
            value={f.bankAccount}
            onChange={(e) => setF({ ...f, bankAccount: e.currentTarget.value })}
          />
        </Group>
        {c.id ? (
          <Select
            label="Status"
            data={['active', 'inactive']}
            value={f.status}
            onChange={(v) => setF({ ...f, status: v })}
            allowDeselect={false}
          />
        ) : null}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!f.code.trim() || !f.name.trim()}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
