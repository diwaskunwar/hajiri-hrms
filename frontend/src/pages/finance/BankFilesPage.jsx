import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Checkbox,
  Group,
  List,
  Modal,
  Paper,
  ScrollArea,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
} from '@mantine/core';
import { IconArrowDown, IconArrowUp, IconCheck, IconDownload, IconFileSpreadsheet, IconPlus, IconTrash, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { finance, money } from '../../api/finance';
import { useAuth } from '../../auth/AuthProvider';
import { EmptyState } from '../../components/EmptyState';
import { SectionTitle } from '../../components/PageHeader';
import { toast } from '../../lib/toast';
import { useQuery } from '../../lib/useQuery';

const STATUS = {
  pending: { label: 'Waiting for approval', color: 'orange' },
  approved: { label: 'Approved', color: 'green' },
  void: { label: 'Voided', color: 'gray' },
};
const DELIMS = [
  { value: ',', label: 'Comma (,)' },
  { value: ';', label: 'Semicolon (;)' },
  { value: '|', label: 'Pipe (|)' },
  { value: '\t', label: 'Tab' },
];

/** Bank salary files from locked pay runs: made by one person, approved by another, then downloaded. */
export default function BankFilesPage() {
  const { user } = useAuth();
  const runs = useQuery(() => finance.payRuns(), []);
  const fmts = useQuery(() => finance.bankFormats(), []);
  const files = useQuery(() => finance.bankFiles(), []);
  const [runId, setRunId] = useState(null);
  const [formatId, setFormatId] = useState(null);
  const [busy, setBusy] = useState(null);
  const [layout, setLayout] = useState(null);
  const [made, setMade] = useState(null);

  const formats = fmts.data?.formats ?? [];
  const fmt = formatId ?? formats.find((f) => f.active)?.id ?? null;

  const act = async (name, fn, ok) => {
    setBusy(name);
    try {
      const r = await fn();
      if (ok) toast.ok(ok);
      await files.reload();
      return r;
    } catch (e) {
      toast.err(e);
      return null;
    } finally {
      setBusy(null);
    }
  };

  return (
    <Stack gap="md">
      <SectionTitle hint="Set up a layout to match your bank's bulk-salary template once; each file then needs a second person's approval before download.">
        Bank salary files
      </SectionTitle>
      <Paper withBorder radius="md" p="md">
        <Group align="flex-end" wrap="wrap">
          <Select
            label="Locked pay run"
            placeholder={runs.data?.runs?.length ? 'Choose a run' : 'No locked runs yet'}
            data={(runs.data?.runs ?? []).map((r) => ({
              value: r.id,
              label: `${r.label}${r.runType !== 'regular' ? ` (${r.runType.replace('_', ' ')})` : ''} · ${r.payslips} payslips · ${money(r.net)}`,
            }))}
            value={runId}
            onChange={setRunId}
            w={360}
          />
          <Select
            label="Layout"
            data={formats.filter((f) => f.active).map((f) => ({ value: f.id, label: f.name }))}
            value={fmt}
            onChange={setFormatId}
            w={240}
          />
          <Button
            leftSection={<IconFileSpreadsheet size={16} />}
            disabled={!runId || !fmt}
            loading={busy === 'make'}
            onClick={async () => {
              const r = await act('make', () => finance.makeBankFile(runId, fmt));
              if (r) setMade(r.file);
            }}
          >
            Make file
          </Button>
          <Button variant="subtle" onClick={() => setLayout(formats.find((f) => f.id === fmt) ?? 'new')}>
            Edit layouts
          </Button>
        </Group>
      </Paper>

      {made ? (
        <Alert
          color={made.issues.length ? 'yellow' : 'green'}
          withCloseButton
          onClose={() => setMade(null)}
          title={`${made.rows} payments, ${money(made.total)}`}
        >
          {made.issues.length ? (
            <>
              <Text size="sm">Left out (fix and make the file again if they should be paid now):</Text>
              <List size="sm">
                {made.issues.map((i) => (
                  <List.Item key={i.empCode}>
                    {i.empCode} {i.name}: {i.reason} ({money(i.net)})
                  </List.Item>
                ))}
              </List>
            </>
          ) : (
            <Text size="sm">Everyone with net pay is included. Ask someone else to approve it.</Text>
          )}
        </Alert>
      ) : null}

      {files.error ? <Alert color="red">{files.error}</Alert> : null}
      {!files.loading && !(files.data?.files ?? []).length ? (
        <EmptyState title="No bank files yet" hint="Choose a locked pay run and make one." />
      ) : (
        <Paper withBorder radius="md">
          <ScrollArea>
            <Table verticalSpacing="xs" miw={720}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>File</Table.Th>
                  <Table.Th ta="right">Payments</Table.Th>
                  <Table.Th ta="right">Total</Table.Th>
                  <Table.Th>Made by</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {(files.data?.files ?? []).map((f) => (
                  <Table.Tr key={f.id}>
                    <Table.Td>
                      <Text size="sm">{f.filename}</Text>
                      {f.issues.length ? (
                        <Text size="xs" c="orange">
                          {f.issues.length} left out
                        </Text>
                      ) : null}
                    </Table.Td>
                    <Table.Td ta="right">{f.rows}</Table.Td>
                    <Table.Td ta="right">{money(f.total)}</Table.Td>
                    <Table.Td>
                      <Text size="sm">{f.createdBy}</Text>
                      {f.approvedBy ? (
                        <Text size="xs" c="dimmed">
                          Approved by {f.approvedBy}
                        </Text>
                      ) : null}
                    </Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={STATUS[f.status]?.color}>
                        {STATUS[f.status]?.label}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4} wrap="nowrap" justify="flex-end">
                        {f.status === 'pending' && f.createdBy !== user?.name ? (
                          <Button
                            size="compact-xs"
                            leftSection={<IconCheck size={12} />}
                            loading={busy === `a${f.id}`}
                            onClick={() => act(`a${f.id}`, () => finance.approveBankFile(f.id), 'Approved.')}
                          >
                            Approve
                          </Button>
                        ) : null}
                        {f.status === 'approved' ? (
                          <Button
                            size="compact-xs"
                            variant="light"
                            leftSection={<IconDownload size={12} />}
                            onClick={() => act(`d${f.id}`, () => finance.downloadBankFile(f.id, f.filename))}
                          >
                            Download
                          </Button>
                        ) : null}
                        {f.status !== 'void' ? (
                          <Button
                            size="compact-xs"
                            variant="subtle"
                            color="red"
                            leftSection={<IconX size={12} />}
                            onClick={() => act(`v${f.id}`, () => finance.voidBankFile(f.id), 'Voided.')}
                          >
                            Void
                          </Button>
                        ) : null}
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </ScrollArea>
        </Paper>
      )}
      <Text size="xs" c="dimmed">
        After uploading the file to your bank, mark the pay run as paid on its page (Payroll), with the bank's reference.
      </Text>
      {layout ? (
        <LayoutModal
          layout={layout === 'new' ? null : layout}
          fields={fmts.data?.fields ?? {}}
          onClose={() => setLayout(null)}
          onSaved={async () => {
            setLayout(null);
            await fmts.reload();
          }}
        />
      ) : null}
    </Stack>
  );
}

function LayoutModal({ layout, fields, onClose, onSaved }) {
  const [f, setF] = useState(
    layout
      ? { ...layout }
      : {
          code: '',
          name: '',
          columns: [
            { header: 'Account Number', field: 'accountNumber' },
            { header: 'Amount', field: 'amount' },
          ],
          delimiter: ',',
          header: true,
          active: true,
        },
  );
  const [busy, setBusy] = useState(false);
  const fieldOptions = Object.entries(fields).map(([value, label]) => ({ value, label }));
  const setCol = (i, patch) => setF((x) => ({ ...x, columns: x.columns.map((c, j) => (j === i ? { ...c, ...patch } : c)) }));
  const move = (i, d) =>
    setF((x) => {
      const cols = [...x.columns];
      [cols[i], cols[i + d]] = [cols[i + d], cols[i]];
      return { ...x, columns: cols };
    });

  const save = async () => {
    setBusy(true);
    try {
      const body = { code: f.code, name: f.name, columns: f.columns, delimiter: f.delimiter, header: f.header, active: f.active };
      if (layout?.id) await finance.updateBankFormat(layout.id, body);
      else await finance.createBankFormat(body);
      toast.ok('Layout saved.');
      onSaved();
    } catch (e) {
      toast.err(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal opened onClose={onClose} title={layout ? `Layout: ${layout.name}` : 'New bank layout'} size="lg" centered>
      <Stack>
        <Group grow>
          <TextInput
            label="Name"
            value={f.name}
            onChange={(e) => setF({ ...f, name: e.currentTarget.value })}
            placeholder="Nabil bulk salary"
          />
          <TextInput
            label="Code"
            value={f.code}
            onChange={(e) => setF({ ...f, code: e.currentTarget.value.toLowerCase() })}
            placeholder="nabil"
          />
        </Group>
        <Text size="sm" fw={500}>
          Columns, in the order of your bank's template
        </Text>
        {f.columns.map((c, i) => (
          <Group key={i} gap="xs" wrap="nowrap">
            <Text size="xs" c="dimmed" w={18}>
              {i + 1}
            </Text>
            <TextInput
              size="xs"
              value={c.header}
              onChange={(e) => setCol(i, { header: e.currentTarget.value })}
              placeholder="Header in the file"
              style={{ flex: 1 }}
            />
            <Select size="xs" data={fieldOptions} value={c.field} onChange={(v) => setCol(i, { field: v })} w={200} allowDeselect={false} />
            <ActionIcon size="sm" variant="subtle" color="gray" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Up">
              <IconArrowUp size={14} />
            </ActionIcon>
            <ActionIcon
              size="sm"
              variant="subtle"
              color="gray"
              disabled={i === f.columns.length - 1}
              onClick={() => move(i, 1)}
              aria-label="Down"
            >
              <IconArrowDown size={14} />
            </ActionIcon>
            <ActionIcon
              size="sm"
              variant="subtle"
              color="red"
              disabled={f.columns.length === 1}
              onClick={() => setF({ ...f, columns: f.columns.filter((_, j) => j !== i) })}
              aria-label="Remove"
            >
              <IconTrash size={14} />
            </ActionIcon>
          </Group>
        ))}
        <Button
          size="xs"
          variant="subtle"
          leftSection={<IconPlus size={14} />}
          style={{ alignSelf: 'flex-start' }}
          onClick={() => setF({ ...f, columns: [...f.columns, { header: '', field: 'remarks' }] })}
        >
          Add column
        </Button>
        <Group>
          <Select
            label="Separator"
            data={DELIMS}
            value={f.delimiter}
            onChange={(v) => setF({ ...f, delimiter: v })}
            w={180}
            allowDeselect={false}
          />
          <Checkbox mt="lg" label="Header row" checked={f.header} onChange={(e) => setF({ ...f, header: e.currentTarget.checked })} />
          <Checkbox mt="lg" label="Active" checked={f.active} onChange={(e) => setF({ ...f, active: e.currentTarget.checked })} />
        </Group>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={save} loading={busy} disabled={!f.name.trim() || !f.code.trim() || f.columns.some((c) => !c.header.trim())}>
            Save layout
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
